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

from auto_trade.entry.invalidation import closed_boundary_invalidation_decisive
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
