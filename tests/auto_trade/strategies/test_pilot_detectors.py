from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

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
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.indicators import build_trend_facts
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import EvidenceGroup, OpinionDisposition, Side
from auto_trade.strategies.primitives import ema_lookback
from tests.auto_trade.weapon_fixtures import (
    activated_spec,
    all_detectors,
    assembly,
    repartition_by_mark,
)


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)
#: A_pullback_swing's trend detector warms its EMA50 on exactly ``ema_lookback(50)`` closed 1h
#: bars (strategy/primitives.py:94) — a 50-bar window would have been an SMA, so every H1 fixture
#: here carries the warmed window. The ramp slope is unchanged, so the EMA ordering and the
#: fast/slow separation these tests rely on are the same as with the old 60-bar fixtures.
H1_WARMUP_BARS = ema_lookback(50)


def _bars(
    closes: list[float],
    *,
    minutes: int,
    volumes: list[float] | None = None,
    lows: list[float] | None = None,
    highs: list[float] | None = None,
) -> tuple[CandleBar, ...]:
    volumes = volumes or [100.0] * len(closes)
    lows = lows or [value - 0.5 for value in closes]
    highs = highs or [value + 0.5 for value in closes]
    start = NOW - timedelta(minutes=minutes * len(closes))
    result = []
    previous = closes[0]
    for index, close in enumerate(closes):
        open_time = start + timedelta(minutes=minutes * index)
        result.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + timedelta(minutes=minutes),
                open=previous,
                high=max(highs[index], previous, close),
                low=min(lows[index], previous, close),
                close=close,
                volume=volumes[index],
            )
        )
        previous = close
    return tuple(result)


def _level(
    level_id: str,
    role: LevelRole,
    lo: float,
    mid: float,
    hi: float,
    *,
    touches: int = 3,
    strength: float | None = None,
) -> Level:
    """A SWING level in the shape the PRODUCER actually emits (F9, 2026-07-26).

    The pre-DC-3 fixture invented ``uncertainty=0.15`` on a 2.0-wide band and stamped a 15m
    provenance — neither is producible, and the uncertainty error propagated straight into the
    invalidation boundary (``anchor.lo - uncertainty``), so the tested stop geometry was ~6.7x
    tighter than any real level would give. The producer relations
    (``levels/swing.py``/``levels/book.py``) are:

        uncertainty   = (hi - lo) / 2          # band is the touched-price dispersion
        base_strength = n / (n + 1)            # Laplace shrinkage on the touch count
        provenance TF >= STRUCTURAL_MIN_TIMEFRAME   # H1 floor

    KNOWN residual (deliberate, documented rather than silently wrong): these bands are 2.0 wide at
    price ~100 = 2% of price, whereas the producer caps a band at one round-trip fee (0.1%). Fixing
    that means re-deriving every candle fixture in this file from ``build_level_book``; it is a
    separate slice. What matters for these detector tests is the RELATIONS above, which now hold.
    """
    return Level(
        id=level_id,
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.SWING,
        lo=lo,
        mid=mid,
        hi=hi,
        base_strength=touches / (touches + 1) if strength is None else strength,
        uncertainty=(hi - lo) / 2,
        evidence=LevelEvidence(
            touch_count=touches,
            age_bars=4,
            prominence_atr=1.5,
            source_families=frozenset({"swing"}),
        ),
        provenance=(LevelProvenance("swing_pivot_cluster", "1h", NOW, NOW, "frame-1"),),
    )


def _book() -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        supports=(
            _level("support-deep", LevelRole.SUPPORT, 94.0, 95.0, 96.0),
            _level("support-100", LevelRole.SUPPORT, 99.0, 100.0, 101.0),
        ),
        resistances=(
            _level("resistance-110", LevelRole.RESISTANCE, 109.0, 110.0, 111.0),
            _level("resistance-120", LevelRole.RESISTANCE, 119.0, 120.0, 121.0),
        ),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )


def _snapshot(
    *,
    regime: MarketRegime,
    m15: tuple[CandleBar, ...],
    h1: tuple[CandleBar, ...] | None = None,
    health: DataHealthState = DataHealthState.HEALTHY,
) -> SymbolSnapshot:
    mark_value = m15[-1].close
    mark = Observed(
        mark_value,
        FieldMeta(
            source="binance_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    candles = {Timeframe.M15: m15}
    if h1 is not None:
        candles[Timeframe.H1] = h1
    return SymbolSnapshot(
        frame_id="frame-1",
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={"mark": mark},
        candles=candles,
        trend_facts={
            timeframe: build_trend_facts(series, tf=timeframe)
            for timeframe, series in candles.items()
        },
        data_health=DataHealth(health),
        market_conditions=MarketConditionSet(regime, frozenset(), ("fixture",), NOW, 1),
    )


def _book_at_mark(snapshot: SymbolSnapshot) -> LevelBook:
    """``_book()`` 의 레벨 집합을 이 스냅샷의 마크 기준으로 다시 나눈다.

    규칙과 그 근거(왜 role 을 픽스처가 고정하면 안 되는가)는 ``weapon_fixtures.repartition_by_mark``
    가 단일 출처로 갖는다 — 여기서는 이 파일의 스냅샷에서 마크를 뽑아 그것을 적용할 뿐이다.

    레벨 집합은 그대로 두고 파티션만 규칙대로 다시 나눈다 — 마크가 낮은 다른 전략 테스트들은
    같은 결과를 얻고(무변경), 마크가 레벨을 넘은 돌파 시나리오만 현실과 일치하게 된다.
    """
    return repartition_by_mark(_book(), float(snapshot.fields["mark"].value))


def _opinions(strategy_id: str, snapshot: SymbolSnapshot, *, evaluated_at=NOW):
    spec = activated_spec(strategy_id)
    evaluator = StrategyEvaluator(all_detectors())
    return evaluator.evaluate(
        DetectionContext(snapshot, _book_at_mark(snapshot), spec, evaluated_at),
        situation_hint={
            "A_pullback_swing": "trend_pullback",
            "B_breakout_day": "breakout_retest",
            "S_sweep_reversal_swing": "liquidity_sweep_reclaim",
        }[strategy_id],
    )


def _candidate(opinions, side: Side):
    return next(item for item in opinions if item.side is side)


def test_pullback_detectors_emit_structure_and_trend_for_closed_bar_reclaim() -> None:
    h1 = _bars([80.0 + index for index in range(H1_WARMUP_BARS)], minutes=60)
    m15 = _bars(
        [104.0] * 22 + [102.0, 100.5, 103.0],
        minutes=15,
        lows=[103.5] * 22 + [101.5, 99.8, 100.2],
    )

    opinion = _candidate(
        _opinions("A_pullback_swing", _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1)),
        Side.LONG,
    )

    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert opinion.blueprint_id == "A_PULLBACK_SWING_V1"
    assert {item.detector_id for item in opinion.detections} == {
        "pullback_structure",
        "trend_continuation_quality",
    }
    assert {item.evidence_group for item in opinion.detections} == {
        EvidenceGroup.STRUCTURE,
        EvidenceGroup.TREND_MOMENTUM,
    }
    assert opinion.anchor_hints == ("support-100",)


def test_pullback_long_wick_does_not_relabel_a_distant_level_as_the_entry_anchor() -> None:
    h1 = _bars([80.0 + index for index in range(H1_WARMUP_BARS)], minutes=60)
    m15 = _bars(
        [104.0] * 22 + [102.0, 100.5, 103.0],
        minutes=15,
        lows=[103.5] * 22 + [101.5, 79.5, 100.2],
    )

    opinion = _candidate(
        _opinions("A_pullback_swing", _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1)),
        Side.LONG,
    )

    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert opinion.anchor_hints == ("support-100",)


def test_breakout_requires_both_close_acceptance_retest_and_volume_expansion() -> None:
    # 21 -> 138 (2026-09-04): B_breakout_day 의 M15 요구 봉수가 warmed ATR(14) warm-up
    # 창(wilder_lookback(14)+1 = 141)으로 올라갔다. 배경 구간만 늘리고 마지막 3봉 패턴은
    # 그대로 두어 판정 대상은 바뀌지 않는다.
    closes = [106.0] * 138 + [110.0, 112.0, 112.5]
    volumes = [100.0] * 138 + [100.0, 220.0, 120.0]
    lows = [105.5] * 138 + [109.5, 109.8, 110.4]
    m15 = _bars(closes, minutes=15, volumes=volumes, lows=lows)

    opinion = _candidate(
        _opinions("B_breakout_day", _snapshot(regime=MarketRegime.TRANSITION, m15=m15)),
        Side.LONG,
    )
    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert opinion.blueprint_id == "B_BREAKOUT_DAY_V1"
    assert {item.detector_id for item in opinion.detections} == {
        "breakout_acceptance",
        "breakout_flow_quality",
    }
    assert opinion.anchor_hints == ("resistance-110",)

    weak_volume = list(volumes)
    weak_volume[-2] = 105.0
    weak = _candidate(
        _opinions(
            "B_breakout_day",
            _snapshot(
                regime=MarketRegime.TRANSITION,
                m15=_bars(closes, minutes=15, volumes=weak_volume, lows=lows),
            ),
        ),
        Side.LONG,
    )
    assert weak.disposition is OpinionDisposition.ABSTAIN

    chased_closes = list(closes)
    chased_closes[-1] = 116.0
    chased = _candidate(
        _opinions(
            "B_breakout_day",
            _snapshot(
                regime=MarketRegime.TRANSITION,
                m15=_bars(
                    chased_closes,
                    minutes=15,
                    volumes=volumes,
                    lows=lows,
                    highs=[value + 0.5 for value in chased_closes],
                ),
            ),
        ),
        Side.LONG,
    )
    assert chased.disposition is OpinionDisposition.ABSTAIN


def test_sweep_requires_edge_penetration_reclaim_and_rejection_quality() -> None:
    closes = [104.0] * 22 + [103.0, 101.5]
    volumes = [100.0] * 22 + [240.0, 90.0]
    lows = [103.5] * 22 + [97.8, 100.0]
    highs = [104.5] * 22 + [103.5, 102.0]
    m15 = _bars(closes, minutes=15, volumes=volumes, lows=lows, highs=highs)

    opinion = _candidate(
        _opinions("S_sweep_reversal_swing", _snapshot(regime=MarketRegime.RANGE, m15=m15)),
        Side.LONG,
    )
    assert opinion.disposition is OpinionDisposition.CANDIDATE
    assert opinion.blueprint_id == "S_SWEEP_REVERSAL_SWING_V1"
    assert {item.detector_id for item in opinion.detections} == {
        "range_edge_sweep",
        "sweep_reclaim_quality",
    }
    assert opinion.anchor_hints == ("support-100",)

    # 반증 케이스는 **reclaim 조건 하나만** 어긋나야 뜻이 선다. 구 값 98.5 는 마크까지 끌어내려
    # support-100(mid 100)을 마크 기준 파티션에서 resistances 로 보내버렸고, 그러면 LONG 후보가
    # 애초에 0 이라 "재탈환 못하면 기권한다"가 아니라 "볼 레벨이 없다"를 시험하게 된다(2026-08-10
    # 적대검수: reclaim 연언을 지워도 이 테스트가 통과했다). 100.5 는 레벨을 supports 에 남기고
    # (mid 100 < 100.5) 밴드 상단 101 은 넘지 못하므로, 기권 사유가 reclaim 하나로 좁혀진다.
    no_reclaim = list(closes)
    no_reclaim[-1] = 100.5
    abstain = _candidate(
        _opinions(
            "S_sweep_reversal_swing",
            _snapshot(
                regime=MarketRegime.RANGE,
                m15=_bars(no_reclaim, minutes=15, volumes=volumes, lows=lows, highs=highs),
            ),
        ),
        Side.LONG,
    )
    assert abstain.disposition is OpinionDisposition.ABSTAIN


def test_sweep_prefers_stronger_interacted_edge_not_the_deepest_valid_pierce() -> None:
    book = _book()
    stronger = _level(
        "support-100-strong", LevelRole.SUPPORT, 99.0, 100.0, 101.0, strength=0.95
    )
    weaker = _level(
        "support-99-weak", LevelRole.SUPPORT, 98.0, 99.0, 100.0, strength=0.55
    )
    custom_book = replace(book, supports=(weaker, stronger))
    closes = [104.0] * 22 + [103.0, 101.5]
    series = _bars(
        closes,
        minutes=15,
        volumes=[100.0] * 22 + [240.0, 90.0],
        lows=[103.5] * 22 + [97.5, 100.0],
        highs=[104.5] * 22 + [103.5, 102.0],
    )
    spec = activated_spec("S_sweep_reversal_swing")
    opinions = StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(
            _snapshot(regime=MarketRegime.RANGE, m15=series), custom_book, spec, NOW
        ),
        situation_hint="liquidity_sweep_reclaim",
    )

    assert _candidate(opinions, Side.LONG).anchor_hints == ("support-100-strong",)


def test_bad_ema_configuration_abstains_instead_of_aborting_strategy_evaluation() -> None:
    original = assembly().strategy_registry.require("A_pullback_swing")
    bad = replace(
        original,
        parameters={**original.parameters, "trend_fast_ema": 50.0, "trend_slow_ema": 20.0},
    )
    h1 = _bars([80.0 + index for index in range(H1_WARMUP_BARS)], minutes=60)
    m15 = _bars(
        [104.0] * 22 + [102.0, 100.5, 103.0],
        minutes=15,
        lows=[103.5] * 22 + [101.5, 99.8, 100.2],
    )

    opinions = StrategyEvaluator(all_detectors()).evaluate(
        DetectionContext(
            _snapshot(regime=MarketRegime.TREND, m15=m15, h1=h1), _book(), bad, NOW
        ),
        situation_hint="trend_pullback",
    )

    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)
    assert any(
        "detector_configuration_error:trend_continuation_quality"
        in item.disqualifiers
        for item in opinions
    )


@pytest.mark.parametrize(
    ("strategy_id", "regime", "m15", "h1", "expected_anchor"),
    (
        (
            "A_pullback_swing",
            MarketRegime.TREND,
            _bars(
                [106.0] * 22 + [108.0, 109.5, 107.0],
                minutes=15,
                highs=[106.5] * 22 + [108.5, 109.8, 109.7],
            ),
            _bars([160.0 - index for index in range(H1_WARMUP_BARS)], minutes=60),
            "resistance-110",
        ),
        (
            "B_breakout_day",
            MarketRegime.TRANSITION,
            _bars(
                # 21 -> 138: M15 요구 봉수 141 (warmed ATR warm-up) — 배경만 연장.
                [104.0] * 138 + [100.0, 98.0, 97.5],
                minutes=15,
                volumes=[100.0] * 138 + [100.0, 220.0, 120.0],
                highs=[104.5] * 138 + [100.5, 100.2, 99.2],
            ),
            None,
            "support-100",
        ),
        (
            "S_sweep_reversal_swing",
            MarketRegime.RANGE,
            _bars(
                [106.0] * 22 + [107.0, 108.5],
                minutes=15,
                volumes=[100.0] * 22 + [240.0, 90.0],
                lows=[105.5] * 22 + [106.5, 108.0],
                highs=[106.5] * 22 + [112.5, 109.0],
            ),
            None,
            "resistance-110",
        ),
    ),
)
def test_all_pilot_strategies_have_real_short_mirror_logic(
    strategy_id, regime, m15, h1, expected_anchor
) -> None:
    short = _candidate(
        _opinions(strategy_id, _snapshot(regime=regime, m15=m15, h1=h1)),
        Side.SHORT,
    )

    assert short.disposition is OpinionDisposition.CANDIDATE
    assert len(short.detections) == 2
    assert short.anchor_hints == (expected_anchor,)


@pytest.mark.parametrize(
    ("strategy_id", "regime"),
    (
        ("A_pullback_swing", MarketRegime.TREND),
        ("B_breakout_day", MarketRegime.TRANSITION),
        ("S_sweep_reversal_swing", MarketRegime.RANGE),
    ),
)
def test_pilot_detectors_fail_closed_on_stale_frame(strategy_id, regime) -> None:
    m15 = _bars([100.0] * 25, minutes=15)
    h1 = _bars([80.0 + index for index in range(H1_WARMUP_BARS)], minutes=60)
    opinions = _opinions(
        strategy_id,
        _snapshot(regime=regime, m15=m15, h1=h1),
        evaluated_at=NOW + timedelta(hours=1),
    )
    assert all(item.disposition is OpinionDisposition.ABSTAIN for item in opinions)


def test_discovered_detector_registry_has_exact_owned_detectors() -> None:
    detectors = all_detectors()
    assert set(detectors) == {
        "pullback_structure",
        "trend_continuation_quality",
        "a5_pullback_breakout_structure",
        "a5_htf_trend_alignment",
        "a6_breakdown_short_structure",
        "a6_breakout_long_structure",
        "bm2_squeeze_breakout_structure",
        "bm2_squeeze_volume_expansion",
        "breakout_acceptance",
        "breakout_flow_quality",
        "range_edge_sweep",
        "sweep_reclaim_quality",
        "fvg_reclaim_structure",
        "trendline_bounce_structure",
        "naked_poc_magnet_reversal",
        "scalp3m_closed_band_rejection",
        "bm1_m15_trend_momentum",
        "bm1_m15_volume_flow",
        "bm3_supertrend_flip_structure",
        "bm3_flip_volume_expansion",
        "c1_double_top_structure",
        "c1_double_bottom_structure",
        "c1_head_shoulders_structure",
        "c1_inverse_head_shoulders_structure",
        "c1_rising_wedge_structure",
        "c1_falling_wedge_structure",
        "c2_bear_flag_structure",
        "c2_bull_flag_structure",
        "c2_descending_triangle_structure",
        "c2_ascending_triangle_structure",
        "rf1_keltner_rsi_band_reentry",
        "rf1_vwap_sigma_band_reversion",
        "rf3_crowd_top_divergence_fade",
        "rf4_funding_contrarian_fade",
        "rf6_lsr_flat_funding_fade",
        "r_gex_expiry_pin_fade",
    }
    registry = assembly().strategy_registry
    for spec in registry.specs:
        assert all(detectors[item].strategy_id == spec.strategy_id for item in spec.detector_ids)
