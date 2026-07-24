"""S3b structure-aware profit-barrier rejection producer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.levels.models import LevelBookQuality, LevelKind, LevelRole
from auto_trade.manage.barrier_facts import (
    ProfitBarrierConfig,
    classify_profit_barrier_situation,
)
from auto_trade.manage.models import Situation
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

from tests.auto_trade.manage.test_payoff import _book, _frame, _hvn_support, _level, _position

CFG = ProfitBarrierConfig()  # min_favorable_r 0.3
WM = datetime(2026, 7, 25, 0, 0, tzinfo=timezone.utc)


def _bar(*, low: float, high: float, close: float) -> CandleBar:
    return CandleBar(
        open_time=WM - timedelta(hours=1),
        close_time=WM,
        open=(low + high) / 2.0,
        high=high,
        low=low,
        close=close,
        volume=10.0,
    )


def _hvn_resistance(lo, mid, hi):
    return _level(LevelRole.RESISTANCE, LevelKind.VPVR_HVN, lo, mid, hi)


def _short_frame(mark: float):
    # entry 100, mark below entry = a SHORT in profit; support at mid 88 sits below the mark.
    return _frame(mark_price=mark, position=_position(side=Side.SHORT, entry_price=100.0))


def _long_frame(mark: float):
    return _frame(mark_price=mark, position=_position(side=Side.LONG, entry_price=100.0))


def test_short_bank_when_support_rejects_the_breakdown():
    # SHORT, support mid=88; bar low 87 pierced it but CLOSE 89 is back above → support held (bounce)
    # → PROFIT_BARRIER_REJECTION (bank the winner at the structure).
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=87.0, high=91.0, close=89.0)
    facts = classify_profit_barrier_situation(
        _short_frame(90.0), book, (bar,), favorable_r=0.5, config=CFG
    )
    assert len(facts) == 1
    assert facts[0].situation is Situation.PROFIT_BARRIER_REJECTION


def test_short_no_fire_when_support_decisively_breaks():
    # bar CLOSED below the support (broke down) → thesis continues → no fire (let the runner run).
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=85.0, high=90.0, close=87.0)  # close 87 <= 88 = broke
    facts = classify_profit_barrier_situation(
        _short_frame(88.0), book, (bar,), favorable_r=0.5, config=CFG
    )
    assert facts == ()


def test_short_no_fire_when_bar_never_reaches_the_support():
    # low 92 never pierced the support 88 → not tested → abstain.
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=92.0, high=95.0, close=93.0)
    facts = classify_profit_barrier_situation(
        _short_frame(94.0), book, (bar,), favorable_r=0.5, config=CFG
    )
    assert facts == ()


def test_long_bank_when_resistance_rejects_the_breakout():
    # LONG mirror: resistance mid=112; bar high 113 pierced it, CLOSE 111 back below → resistance held.
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=109.0, high=113.0, close=111.0)
    facts = classify_profit_barrier_situation(
        _long_frame(110.0), book, (bar,), favorable_r=0.5, config=CFG
    )
    assert len(facts) == 1
    assert facts[0].situation is Situation.PROFIT_BARRIER_REJECTION


def test_long_no_fire_when_resistance_decisively_breaks():
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=110.0, high=115.0, close=113.0)  # close 113 >= 112 = broke up
    facts = classify_profit_barrier_situation(
        _long_frame(112.0), book, (bar,), favorable_r=0.5, config=CFG
    )
    assert facts == ()


def test_no_fire_on_a_non_winner():
    # A barrier touch on a loser is NOT a take-profit — the invalidation/stop governs it.
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=87.0, high=91.0, close=89.0)
    facts = classify_profit_barrier_situation(
        _short_frame(90.0), book, (bar,), favorable_r=0.1, config=CFG  # < 0.3 floor
    )
    assert facts == ()
    # None favorable_r also abstains (never bank on an unevaluable R).
    assert classify_profit_barrier_situation(
        _short_frame(90.0), book, (bar,), favorable_r=None, config=CFG
    ) == ()


def test_self_latch_no_fire_when_a_partial_episode_is_already_open():
    # S3b self-latch (quant S1 fix): once a partial-exit episode is open (durable tp1_residual_floor
    # set → partial_episode_consumed), the barrier abstains so it banks ONCE then yields the P3
    # election to the protective trail (no frozen-SL re-fire while price hovers at the level).
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=87.0, high=91.0, close=89.0)  # a genuine rejection bar
    latched = _frame(
        mark_price=90.0,
        position=_position(side=Side.SHORT, entry_price=100.0, partial_episode_consumed=True),
    )
    assert classify_profit_barrier_situation(
        latched, book, (bar,), favorable_r=0.5, config=CFG
    ) == ()
    # ...and the SAME rejection DOES fire when the episode is not yet open (opens it once).
    fresh = _frame(mark_price=90.0, position=_position(side=Side.SHORT, entry_price=100.0))
    assert len(classify_profit_barrier_situation(fresh, book, (bar,), favorable_r=0.5, config=CFG)) == 1


def test_no_fire_without_a_major_barrier():
    # No VPVR HVN/POC on the profit side → abstain (a minor level does not anchor a structure exit).
    book = _book(supports=())
    bar = _bar(low=87.0, high=91.0, close=89.0)
    assert classify_profit_barrier_situation(
        _short_frame(90.0), book, (bar,), favorable_r=0.5, config=CFG
    ) == ()


def test_no_fire_on_unusable_book_or_no_candle():
    book_bad = _book(supports=(_hvn_support(86.0, 88.0, 90.0),), quality=LevelBookQuality.UNUSABLE)
    bar = _bar(low=87.0, high=91.0, close=89.0)
    assert classify_profit_barrier_situation(
        _short_frame(90.0), book_bad, (bar,), favorable_r=0.5, config=CFG
    ) == ()
    good = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    assert classify_profit_barrier_situation(
        _short_frame(90.0), good, (), favorable_r=0.5, config=CFG
    ) == ()
