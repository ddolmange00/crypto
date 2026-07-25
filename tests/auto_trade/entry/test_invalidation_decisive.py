"""S1 (2026-07-24) chop-shakeout: closed_boundary_invalidation_decisive ATR-margin math.

The helper decides whether a CLOSED-bar invalidation breach is DECISIVE (cleared the ATR noise
band) or MARGINAL (chop false-break → hold). Only ``scenario.side``,
``scenario.invalidation.boundary``, ``leg.trigger.timeframe``, ``snapshot.candles`` and
``snapshot.coherent_watermark`` are read, so lightweight stubs + real ``CandleBar``/``wilder_atr``
exercise the pure math without a full ScenarioCandidate/SymbolSnapshot.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from auto_trade.entry.invalidation import (
    closed_boundary_invalidation_decisive,
    closed_boundary_invalidation_held,
)
from auto_trade.observe.models import CandleBar, Timeframe
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 24, 0, 0, tzinfo=timezone.utc)
_TF = Timeframe.M15


def _series(last_close: float, *, n: int = 16, high: float = 102.0, low: float = 98.0):
    """n closed M15 candles: constant high/low (TR=4 → ATR=4), last bar's close = ``last_close``."""
    bars = []
    for i in range(n):
        open_time = NOW + timedelta(minutes=15 * i)
        close_time = open_time + timedelta(minutes=15)
        close = last_close if i == n - 1 else 100.0
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=close_time,
                open=100.0,
                high=high,
                low=low,
                close=close,
                volume=1.0,
            )
        )
    return tuple(bars)


def _inputs(side: Side, boundary: float, last_close: float, *, n: int = 16):
    scenario = SimpleNamespace(side=side, invalidation=SimpleNamespace(boundary=boundary))
    leg = SimpleNamespace(trigger=SimpleNamespace(timeframe=_TF.value))
    series = _series(last_close, n=n)
    watermark = series[-1].close_time
    snapshot = SimpleNamespace(candles={_TF: series}, coherent_watermark=watermark)
    return scenario, leg, snapshot


def test_marginal_break_inside_atr_band_is_not_decisive():
    # boundary 100 long, last close 99.5 → breach 0.5; ATR=4, atr_mult 0.25 → band 1.0 → 0.5<1.0.
    scenario, leg, snapshot = _inputs(Side.LONG, 100.0, 99.5)
    assert closed_boundary_invalidation_decisive(
        scenario, leg, snapshot, atr_mult=0.25
    ) is False


def test_decisive_break_beyond_atr_band_is_decisive():
    # last close 98.5 → breach 1.5; band 1.0 → 1.5>=1.0 → decisive.
    scenario, leg, snapshot = _inputs(Side.LONG, 100.0, 98.5)
    assert closed_boundary_invalidation_decisive(
        scenario, leg, snapshot, atr_mult=0.25
    ) is True


def test_no_breach_returns_none():
    # last close 100.5 is on the safe side of the long boundary → breach <= 0 → N/A.
    scenario, leg, snapshot = _inputs(Side.LONG, 100.0, 100.5)
    assert closed_boundary_invalidation_decisive(
        scenario, leg, snapshot, atr_mult=0.25
    ) is None


def test_zero_mult_makes_any_breach_decisive_pre_s1_rollback():
    # atr_mult 0 → band 0 → any positive breach is decisive → fires (pre-S1 always-fire rollback).
    scenario, leg, snapshot = _inputs(Side.LONG, 100.0, 99.99)
    assert closed_boundary_invalidation_decisive(
        scenario, leg, snapshot, atr_mult=0.0
    ) is True


def test_insufficient_candles_for_atr_returns_none_fail_safe():
    # < period+1 bars → wilder_atr None → cannot judge noise → None (caller keeps existing behaviour).
    scenario, leg, snapshot = _inputs(Side.LONG, 100.0, 98.5, n=10)
    assert closed_boundary_invalidation_decisive(
        scenario, leg, snapshot, atr_mult=0.25, atr_period=14
    ) is None


def test_short_side_is_mirrored():
    # short boundary 100, last close 101.5 → breach 1.5 (above boundary); band 1.0 → decisive.
    scenario, leg, snapshot = _inputs(Side.SHORT, 100.0, 101.5)
    assert closed_boundary_invalidation_decisive(
        scenario, leg, snapshot, atr_mult=0.25
    ) is True
    # short marginal: close 100.5 → breach 0.5 < band 1.0 → not decisive.
    scenario, leg, snapshot = _inputs(Side.SHORT, 100.0, 100.5)
    assert closed_boundary_invalidation_decisive(
        scenario, leg, snapshot, atr_mult=0.25
    ) is False


# ============ reclaim-tolerance hold (2026-07-25 premature-stop 근본수정) ============


def _held_inputs(side: Side, boundary: float, prev_close: float, last_close: float):
    """A closed series whose LAST TWO bars close at prev_close / last_close (others = 100.0)."""
    scenario = SimpleNamespace(side=side, invalidation=SimpleNamespace(boundary=boundary))
    leg = SimpleNamespace(trigger=SimpleNamespace(timeframe=_TF.value))
    series = list(_series(last_close, n=16))
    prev = series[-2]
    series[-2] = CandleBar(
        open_time=prev.open_time, close_time=prev.close_time, open=prev.open,
        high=prev.high, low=prev.low, close=prev_close, volume=prev.volume,
    )
    series = tuple(series)
    snapshot = SimpleNamespace(candles={_TF: series}, coherent_watermark=series[-1].close_time)
    return scenario, leg, snapshot


def test_held_true_when_two_consecutive_closed_breaks():
    # LONG boundary 100: prior bar 98 (broke) + last bar 98 (broke) → break persisted → held True → fires.
    scenario, leg, snapshot = _held_inputs(Side.LONG, 100.0, 98.0, 98.0)
    assert closed_boundary_invalidation_held(scenario, leg, snapshot) is True


def test_held_false_on_a_fresh_single_bar_break():
    # prior bar 100.5 (INSIDE) + last bar 98 (broke) → the break is fresh/provisional → held False →
    # STRUCTURAL_INVALIDATION is suppressed this tick (wait one bar; a next-bar reclaim then survives).
    scenario, leg, snapshot = _held_inputs(Side.LONG, 100.0, 100.5, 98.0)
    assert closed_boundary_invalidation_held(scenario, leg, snapshot) is False


def test_held_reads_only_the_prior_bar_reclaim_handled_by_breached():
    # prior bar 98 (broke) + last bar 100.5 (RECLAIMED inside) → held reads only the prior bar → True.
    # (The reclaim itself is caught by closed_boundary_invalidation_evaluator returning breached=False,
    # so the classifier does not fire regardless — held only governs the FIRST break bar.)
    scenario, leg, snapshot = _held_inputs(Side.LONG, 100.0, 98.0, 100.5)
    assert closed_boundary_invalidation_held(scenario, leg, snapshot) is True


def test_held_short_side_mirrored():
    # SHORT boundary 100: prior 102 (broke above) + last 102 (broke) → held True.
    scenario, leg, snapshot = _held_inputs(Side.SHORT, 100.0, 102.0, 102.0)
    assert closed_boundary_invalidation_held(scenario, leg, snapshot) is True
    # prior 99.5 (inside) + last 102 (broke) → fresh single-bar break → held False.
    scenario, leg, snapshot = _held_inputs(Side.SHORT, 100.0, 99.5, 102.0)
    assert closed_boundary_invalidation_held(scenario, leg, snapshot) is False


def test_held_none_when_fewer_than_two_closed_bars_fail_safe():
    # < 2 closed bars → cannot inspect the prior bar → None → classifier keeps the single-bar fire.
    scenario = SimpleNamespace(side=Side.LONG, invalidation=SimpleNamespace(boundary=100.0))
    leg = SimpleNamespace(trigger=SimpleNamespace(timeframe=_TF.value))
    series = _series(98.0, n=1)
    snapshot = SimpleNamespace(candles={_TF: series}, coherent_watermark=series[-1].close_time)
    assert closed_boundary_invalidation_held(scenario, leg, snapshot) is None
    # unsupported TF / no closed bar → None (ValueError path).
    bad = SimpleNamespace(candles={}, coherent_watermark=NOW)
    assert closed_boundary_invalidation_held(scenario, leg, bad) is None
