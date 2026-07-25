"""S3b structure-aware profit-barrier rejection producer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.levels.models import LevelBookQuality, LevelKind, LevelRole
from auto_trade.manage.barrier_facts import (
    ProfitBarrierConfig,
    classify_profit_barrier_situation,
    pyramid_structure_reads,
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


def _hvn_resistance(lo, mid, hi, timeframe: str = "1h"):
    return _level(LevelRole.RESISTANCE, LevelKind.VPVR_HVN, lo, mid, hi, timeframe)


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


# =============== B1 pyramid structure reads (the OPPOSITE FACE of rejection) ================
# continuation_break = a decisive thesis-direction close THROUGH a major level (barrier BROKEN, not
# rejected); barrier_room_ok = runway to the next opposing barrier (fail-closed on unusable book).

# A flat 2.0-range series (ATR == 2.0 exactly) for the room measure; the last bar is the read bar.
def _flat(n: int):
    return tuple(_bar(low=99.0, high=101.0, close=100.0) for _ in range(n))


def test_continuation_break_long_into_blue_sky_has_no_forward_barrier():
    # bar opens 111 (below R mid 112) and CLOSES 113 (above it) → a fresh thesis-direction break of the
    # TOP-MOST major level → clear runway but NO forward objective (a potential blow-off; adds.py bars it).
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=108.0, high=114.0, close=113.0)  # open == 111
    reads = pyramid_structure_reads(_long_frame(113.0), book, (bar,), config=CFG)
    assert reads.continuation_break is True
    assert reads.barrier_room_ok is True   # nothing above mark 113 → clear runway
    assert reads.forward_barrier is False  # ...but no next objective → a continuation add is barred


def test_continuation_break_long_with_forward_barrier_is_a_measured_move():
    # break R1@112 with a FAR R2@130 above (a defined next objective + ample room) → all three True.
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0), _hvn_resistance(128.0, 130.0, 132.0)))
    candles = _flat(15) + (_bar(low=108.0, high=114.0, close=113.0),)
    reads = pyramid_structure_reads(_long_frame(113.0), book, candles, config=CFG)
    assert reads.continuation_break is True
    assert reads.barrier_room_ok is True   # R2 130 is far above mark 113 (>> 1 ATR)
    assert reads.forward_barrier is True   # a defined next objective exists → measured continuation


def test_continuation_break_short_when_close_clears_a_major_support():
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=85.0, high=92.0, close=87.0)  # open == 88.5 (above 88), close 87 (below) → break
    reads = pyramid_structure_reads(_short_frame(87.0), book, (bar,), config=CFG)
    assert reads.continuation_break is True
    assert reads.barrier_room_ok is True    # nothing below mark 87 → clear runway
    assert reads.forward_barrier is False   # top-most support broken → no next objective


def test_no_continuation_break_when_close_stays_below_resistance():
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=108.0, high=113.0, close=111.5)  # open 110.5 below 112, close 111.5 still below
    reads = pyramid_structure_reads(_long_frame(111.5), book, (bar,), config=CFG)
    assert reads.continuation_break is False


def test_no_continuation_break_when_bar_open_already_past_the_level_fresh_break_only():
    # open 115 is already ABOVE the only resistance 112 → its nearest overhead obstacle is None, so a
    # held break does NOT re-fire tick after tick.
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=113.0, high=117.0, close=116.0)  # open == 115
    reads = pyramid_structure_reads(_long_frame(116.0), book, (bar,), config=CFG)
    assert reads.continuation_break is False


def test_barrier_room_denied_when_next_barrier_within_one_atr():
    # ATR == 2.0 (flat series); resistance mid 101 is only 1.0 above mark 100 (< 1.0*ATR = 2.0) → no room.
    book = _book(resistances=(_hvn_resistance(100.5, 101.0, 101.5),))
    reads = pyramid_structure_reads(_long_frame(100.0), book, _flat(16), config=CFG)
    assert reads.barrier_room_ok is False


def test_barrier_room_ok_when_next_barrier_beyond_one_atr():
    # resistance mid 103 is 3.0 above mark 100 (> 1.0*ATR = 2.0) → runway to run.
    book = _book(resistances=(_hvn_resistance(102.5, 103.0, 103.5),))
    reads = pyramid_structure_reads(_long_frame(100.0), book, _flat(16), config=CFG)
    assert reads.barrier_room_ok is True


def test_barrier_room_fail_closed_when_atr_uncomputable_and_a_barrier_exists():
    # A single bar → wilder_atr(period 14) is None → cannot measure room → fail-closed (a risk increase
    # never fires on an unmeasurable runway) WHEN a barrier is present.
    book = _book(resistances=(_hvn_resistance(102.5, 103.0, 103.5),))
    reads = pyramid_structure_reads(_long_frame(100.0), book, (_bar(low=99.0, high=101.0, close=100.0),), config=CFG)
    assert reads.barrier_room_ok is False


def test_pyramid_reads_fail_closed_on_unusable_book_and_no_candle():
    book_bad = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),), quality=LevelBookQuality.UNUSABLE)
    reads = pyramid_structure_reads(_long_frame(113.0), book_bad, _flat(16), config=CFG)
    assert (reads.continuation_break, reads.barrier_room_ok, reads.forward_barrier) == (False, False, False)
    good = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    reads2 = pyramid_structure_reads(_long_frame(113.0), good, (), config=CFG)
    assert (reads2.continuation_break, reads2.barrier_room_ok, reads2.forward_barrier) == (False, False, False)
