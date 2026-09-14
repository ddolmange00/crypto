"""U12b — 대표님이 지목한 셋업이 **실제로 발화하는가** (합성 테이프 · 실 생산자 · 실 경계).

대표님 2026-09-13: *"지지구간 여러번 리테스트하고 반등 나올때 롱 들어가고 직전 저점에 스탑 걸고
롱칠 자리인데 거기서 왜 숏을 친거지?"*

이 파일은 그 문장을 **끝까지** 검증한다: 3m 테이프 → ``build_level_book``(실 생산자) →
``StrategyEvaluator``(실 검출기) → ``materialize_scenario``(실 경계 + U12b 게이트) → LONG 후보의
진입·스톱·목표 좌표. astra A8 §S2 가 지적한 "롱 발화 검증이 없다"에 대한 답이며, 근거리 생산자를
제거하면 이 검증이 **실패해야** 한다(그 뮤테이션도 아래에 있다).

좌표는 2026-09-13 SOLUSDT 실 테이프의 모양을 따른다(99.4~99.5 다중 리테스트 → 13:24 플러시
99.38 → 13:33/13:36 반등 종가 99.64/99.74). 합성인 이유는 회귀 테스트가 라이브 저장소에 의존하면
안 되기 때문이다.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelRole
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.indicators import build_trend_facts
from auto_trade.market_data.models import timeframe_seconds
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.app.composition import assemble_weapons
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.models import Side
from auto_trade.strategies.spec import StrategyState

_START = datetime(2026, 9, 13, 10, 30, tzinfo=timezone.utc)
_STRATEGY = "A_pullback_swing"


def _bar(index: int, o: float, h: float, l: float, c: float, volume: float = 5_000.0) -> CandleBar:
    open_time = _START + timedelta(minutes=3 * index)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(minutes=3),
        open=o,
        high=h,
        low=l,
        close=c,
        volume=volume,
    )


def _tape() -> tuple[CandleBar, ...]:
    """다중 리테스트 바닥 [99.50, 99.51] → 플러시 99.38 → 반등 종가 99.64/99.74."""
    rows: list[tuple[float, float, float, float]] = []
    # 워밍업 구간 — ATR(14)이 수렴하려면 ``wilder_lookback(14)`` 봉이 필요하다(도면이 "직전
    # 저점 아래" 버퍼를 그 ATR 로 재므로, 짧은 픽스처면 버퍼가 조용히 0 이 된다). 근거리 창은
    # 마지막 50 봉이므로 이 구간은 근거리 파티션에 들어가지 않는다.
    for step in range(120):
        top = 100.20 + (step % 5) * 0.02
        rows.append((top, top + 0.04, top - 0.05, top - 0.01))
    # 위쪽에서 내려오는 도입부 — 3m 창의 range 가 수수료 폭을 넘게 만든다(abstain 방지).
    for step in range(18):
        top = 100.30 - step * 0.04
        rows.append((top, top + 0.05, top - 0.06, top - 0.03))
    # 1·2차 리테스트: 저점이 밴드에 닿고 **밴드 위로 마감**한다(= 되돌림).
    rows += [
        (99.60, 99.63, 99.50, 99.58),
        (99.58, 99.66, 99.55, 99.63),
        (99.63, 99.68, 99.58, 99.60),
        (99.60, 99.62, 99.51, 99.59),
        # 위쪽 천장을 두 번 만든다(목표가 될 구조) — 이웃 고점보다 확실히 높은 두 스파이크.
        (99.59, 100.00, 99.56, 99.68),
        (99.68, 99.72, 99.62, 99.65),
        (99.65, 99.69, 99.50, 99.57),
        (99.57, 99.64, 99.54, 99.62),
        (99.62, 100.00, 99.57, 99.60),
        (99.60, 99.61, 99.51, 99.56),
        (99.56, 99.63, 99.53, 99.61),
        (99.61, 99.70, 99.59, 99.69),
        (99.69, 99.78, 99.66, 99.76),
        (99.76, 99.78, 99.64, 99.67),
        (99.67, 99.69, 99.58, 99.60),
        # 플러시 — 반등 전 마지막 저점(대표님의 "직전 저점").
        (99.59, 99.63, 99.38, 99.48),
        (99.47, 99.54, 99.47, 99.50),
        (99.51, 99.57, 99.47, 99.52),
        # 반등 두 봉.
        (99.52, 99.66, 99.52, 99.64),
        (99.65, 99.76, 99.62, 99.74),
    ]
    return tuple(_bar(index, *row) for index, row in enumerate(rows))


def _flat_series(timeframe: Timeframe, count: int, watermark: datetime) -> tuple[CandleBar, ...]:
    """그 TF 의 **요구 창을 채우기만 하는** 평탄한 시리즈 — 이 테스트의 주제가 아니다.

    값이 평탄한 것이 의도다: TREND 경로(M15 터치·H1 EMA 정렬)가 우연히 발화해 근거리 경로의
    검증을 오염시키지 않는다.
    """
    step = timedelta(seconds=timeframe_seconds(timeframe))
    # 그 TF 의 격자에 맞춘다 — 요구 게이트가 정렬을 검사한다(``required_candles_misaligned``).
    seconds = int(step.total_seconds())
    aligned = datetime.fromtimestamp(
        int(watermark.timestamp()) // seconds * seconds, timezone.utc
    )
    bars = []
    for index in range(count):
        close_time = aligned - step * (count - 1 - index)
        bars.append(
            CandleBar(
                open_time=close_time - step,
                close_time=close_time,
                open=100.0,
                high=100.05,
                low=99.95,
                close=100.0,
                volume=1_000.0,
            )
        )
    return tuple(bars)


def _snapshot(tape: tuple[CandleBar, ...], regime: MarketRegime) -> SymbolSnapshot:
    watermark = tape[-1].close_time
    mark = Observed(
        tape[-1].close,
        FieldMeta(
            source="binance_public",
            event_time=watermark,
            received_time=watermark,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    # 이 무기의 SPEC 은 M15·H1 창과 H1 추세 오르간을 **선언**한다(TREND 경로가 쓴다).
    # 프로덕션 프레임에는 셋 다 있으므로(무기고가 1m~4h 를 전부 fetch 한다) 픽스처도
    # 갖춰야 한다 — 없으면 요구 게이트가 검출기 실행 **전에** 프레임을 닫아, 이 테스트가
    # 검증하려는 근거리 경로에 아예 닿지 못한다.
    candles = {
        Timeframe.M3: tape,
        Timeframe.M15: _flat_series(Timeframe.M15, 40, watermark),
        Timeframe.H1: _flat_series(Timeframe.H1, 200, watermark),
    }
    return SymbolSnapshot(
        frame_id="frame-u12b",
        symbol="SOLUSDT",
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={"mark": mark},
        candles=candles,
        trend_facts={
            timeframe: build_trend_facts(series, tf=timeframe)
            for timeframe, series in candles.items()
        },
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(regime, frozenset(), ("fixture",), watermark, 1),
    )


def _held_floor(book):
    return [
        level
        for level in book.near_levels
        if level.role is LevelRole.SUPPORT and level.evidence.held_direction == "up"
    ]


def test_the_near_producer_publishes_the_multi_retest_floor_the_owner_described():
    tape = _tape()
    book = build_level_book(_snapshot(tape, MarketRegime.TRANSITION), LevelConfig())
    floors = _held_floor(book)
    assert floors, f"near partition: {[(l.mid, l.evidence.held_direction) for l in book.near_levels]}"
    floor = max(floors, key=lambda level: level.mid)
    assert floor.lo <= 99.51 and floor.hi >= 99.50
    assert (floor.evidence.rejection_count or 0) >= 2
    assert floor.evidence.held_intact is True


def _opinions(snapshot, book):
    assembly = assemble_weapons()
    spec = assembly.strategy_registry.require(_STRATEGY)
    evaluator = StrategyEvaluator(assembly.detectors)
    return spec, assembly, evaluator.evaluate(
        DetectionContext(snapshot, book, spec, snapshot.coherent_watermark),
        situation_hint="level_pullback_reclaim",
    )


def test_the_owner_long_fires_and_the_gate_passes_it():
    """반등 봉이 닫힌 프레임에서 **LONG 후보가 실제로 나오고**, U12b 게이트가 통과시킨다."""
    tape = _tape()
    snapshot = _snapshot(tape, MarketRegime.TRANSITION)
    book = build_level_book(snapshot, LevelConfig())
    spec, assembly, opinions = _opinions(snapshot, book)
    longs = [item for item in opinions if item.side is Side.LONG and not item.disqualifiers]
    assert longs, [
        (item.side.value, item.disqualifiers, tuple(item.group_scores)) for item in opinions
    ]
    result = materialize_scenario(
        longs[0],
        book,
        snapshot,
        assembly.blueprint_registry,
        strategy_state=StrategyState.ACTIVE,
    )
    assert result.action is MaterializationAction.MATERIALIZED, result.code
    candidate = result.candidate
    leg = candidate.legs[0]
    # 진입은 그 수평선 위, 스톱은 **플러시 저점(99.38) 아래**, 목표는 위쪽 구조.
    assert leg.band.low >= 99.49
    # 스톱 = 플러시 저점(99.38) − ATR 버퍼(0.25×ATR3m). 버퍼가 양수여야 한다.
    assert candidate.invalidation.boundary < 99.38
    assert candidate.payoff.targets[0].band.low > leg.band.high


def test_without_the_near_producer_the_same_tape_fires_nothing():
    """뮤테이션: 근거리 생산을 끄면 같은 테이프에서 LONG 후보가 **사라진다**.

    astra A8 §S2 가 정확히 이 검증의 부재를 지적했다 — 종전 24 개 테스트는 스윙 생산자를
    메모리에서 제거해도 전부 통과했다.
    """
    tape = _tape()
    snapshot = _snapshot(tape, MarketRegime.TRANSITION)
    book = build_level_book(snapshot, LevelConfig())
    stripped = replace(book, near_levels=())
    _spec, _assembly, opinions = _opinions(snapshot, stripped)
    longs = [item for item in opinions if item.side is Side.LONG and not item.disqualifiers]
    assert not longs


def test_trend_regime_behaviour_is_unchanged_by_the_near_path():
    """TREND 경로는 종전 그대로 M15 봉으로 판정한다 — 이 테이프엔 M15 가 없으므로 기권."""
    tape = _tape()
    snapshot = _snapshot(tape, MarketRegime.TREND)
    book = build_level_book(snapshot, LevelConfig())
    _spec, _assembly, opinions = _opinions(snapshot, book)
    assert all(item.disqualifiers for item in opinions)
