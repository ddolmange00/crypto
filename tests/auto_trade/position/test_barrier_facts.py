"""S3b structure-aware profit-barrier rejection producer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.models import LevelBookQuality, LevelKind, LevelRole
from auto_trade.position.barrier_facts import (
    ProfitBarrierConfig,
    classify_profit_barrier_read,
    classify_profit_barrier_situation,
    pyramid_structure_reads,
)
from auto_trade.position.models import Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.service import _runner_slack_mult
from auto_trade.market_data.models import CandleBar, MarketRegime
from auto_trade.strategies.models import Side
from auto_trade.strategies.pattern_primitives import ApproachCharacter

from tests.auto_trade.position.test_adds import _pyramid, _situations
from tests.auto_trade.position.test_payoff import _book, _frame, _hvn_support, _level, _position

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


# =============== S3 접근-성격 판단층 (approach-character conditional bank) ================


def _approach(
    *,
    approaching: str,
    character: str = "panic",
    predicts: str = "break",
    aligned=True,
):
    return ApproachCharacter(
        rsi=75.0,
        vol_ratio=2.5,
        approach_speed_pct=4.0,
        approaching=approaching,
        character=character,
        predicts=predicts,
        thesis_aligned=aligned,
    )


def _long_rejection():
    # The baseline LONG rejection cell: resistance mid=112, bar pierced (high 113) and closed back
    # below (111) — fires without an approach read (locked by test_long_bank_... above).
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=109.0, high=113.0, close=111.0)
    return _long_frame(110.0), book, (bar,)


def _short_rejection():
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=87.0, high=91.0, close=89.0)
    return _short_frame(90.0), book, (bar,)


def test_long_panic_break_approach_suppresses_the_bank():
    # S3: a PANIC thesis-direction thrust into the resistance (the study's RSI>=70 + vol2x + sharp
    # cell -> 82.0% BREAK) means the one-bar rejection is statistically a fake stall — do not bank.
    frame, book, candles = _long_rejection()
    facts = classify_profit_barrier_situation(
        frame, book, candles, favorable_r=0.5, config=CFG,
        approach=_approach(approaching="resistance"),
    )
    assert facts == ()


def test_short_capitulation_approach_suppresses_the_bank():
    # SHORT mirror: capitulation INTO the support (panic cell -> 69% breakdown) — let it run.
    frame, book, candles = _short_rejection()
    facts = classify_profit_barrier_situation(
        frame, book, candles, favorable_r=0.5, config=CFG,
        approach=_approach(approaching="support"),
    )
    assert facts == ()


def test_orderly_hold_approach_keeps_the_bank_and_journals_the_read():
    # An ORDERLY approach (level holds 74%) confirms the rejection — bank as before S3, and the
    # judgment that let it fire rides the evidence refs (audit trail).
    frame, book, candles = _long_rejection()
    facts = classify_profit_barrier_situation(
        frame, book, candles, favorable_r=0.5, config=CFG,
        approach=_approach(
            approaching="resistance", character="orderly", predicts="hold", aligned=False
        ),
    )
    assert len(facts) == 1
    assert "approach:orderly|hold|resistance" in facts[0].evidence_refs


def test_neutral_ambiguous_approach_keeps_the_bank():
    frame, book, candles = _long_rejection()
    facts = classify_profit_barrier_situation(
        frame, book, candles, favorable_r=0.5, config=CFG,
        approach=_approach(
            approaching="resistance", character="neutral", predicts="ambiguous", aligned=None
        ),
    )
    assert len(facts) == 1


def test_missing_approach_is_the_pre_s3_behavior():
    # approach=None (insufficient warmed H1 history / offline caller) = MISSING, never a judgment: the
    # rejection fires exactly as before S3, and the evidence carries no approach ref.
    frame, book, candles = _long_rejection()
    facts = classify_profit_barrier_situation(
        frame, book, candles, favorable_r=0.5, config=CFG, approach=None,
    )
    assert len(facts) == 1
    assert not any(ref.startswith("approach:") for ref in facts[0].evidence_refs)


def test_off_face_approach_read_never_judges():
    # The organ derives the face from the 6-bar speed SIGN; a read classified against the OTHER
    # face (LONG banks at resistance, but the read says "support") is off-cohort noise — it must
    # not suppress even if its fields would otherwise match the panic cell.
    frame, book, candles = _long_rejection()
    facts = classify_profit_barrier_situation(
        frame, book, candles, favorable_r=0.5, config=CFG,
        approach=_approach(approaching="support", predicts="break", aligned=True),
    )
    assert len(facts) == 1


def test_read_splits_observation_from_judgment():
    # 2-lens REFUTE fix: suppression cancels the BANK, never the OBSERVATION — the read carries
    # rejection_observed=True either way, and the suppressed branch journals its reason.
    frame, book, candles = _long_rejection()
    suppressed = classify_profit_barrier_read(
        frame, book, candles, favorable_r=0.5, config=CFG,
        approach=_approach(approaching="resistance"),
    )
    assert suppressed.facts == ()
    assert suppressed.rejection_observed is True
    assert suppressed.bank_suppressed_by is not None
    assert suppressed.bank_suppressed_by.startswith("panic|break|resistance|")
    fired = classify_profit_barrier_read(
        frame, book, candles, favorable_r=0.5, config=CFG, approach=None,
    )
    assert len(fired.facts) == 1
    assert fired.rejection_observed is True
    assert fired.bank_suppressed_by is None
    # No rejection at all (bar never reached the level) -> nothing observed.
    calm_bar = _bar(low=109.5, high=110.5, close=110.0)
    nothing = classify_profit_barrier_read(
        frame, book, (calm_bar,), favorable_r=0.5, config=CFG,
        approach=_approach(approaching="resistance"),
    )
    assert nothing.facts == () and nothing.rejection_observed is False
    assert nothing.bank_suppressed_by is None


def test_low_tf_barrier_is_outside_the_suppression_cohort():
    # quant REFUTE F2: the study's discrimination belongs to 1h/daily levels (intraday ~31-35% =
    # no discrimination). A rejection at a 3m HVN must NOT be judged by the H1 approach read — the
    # bank fires exactly as pre-S3 even under the panic cell.
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0, timeframe="3m"),))
    bar = _bar(low=109.0, high=113.0, close=111.0)
    read = classify_profit_barrier_read(
        _long_frame(110.0), book, (bar,), favorable_r=0.5, config=CFG,
        approach=_approach(approaching="resistance"),
    )
    assert len(read.facts) == 1  # fired despite the panic cell — off-cohort barrier
    assert read.bank_suppressed_by is None


def test_misaligned_break_prediction_keeps_the_bank():
    # predicts=break AGAINST the thesis (thesis_aligned False) is the adverse-break cell — the
    # level breaking the wrong way is precisely a reason to bank, never to suppress.
    frame, book, candles = _long_rejection()
    facts = classify_profit_barrier_situation(
        frame, book, candles, favorable_r=0.5, config=CFG,
        approach=_approach(approaching="resistance", predicts="break", aligned=False),
    )
    assert len(facts) == 1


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
    reads = pyramid_structure_reads(_long_frame(113.0), book, _flat(1) + (bar,), config=CFG)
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
    reads = pyramid_structure_reads(_short_frame(87.0), book, _flat(1) + (bar,), config=CFG)
    assert reads.continuation_break is True
    assert reads.barrier_room_ok is True    # nothing below mark 87 → clear runway
    assert reads.forward_barrier is False   # top-most support broken → no next objective


def test_no_continuation_break_when_close_stays_below_resistance():
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=108.0, high=113.0, close=111.5)  # open 110.5 below 112, close 111.5 still below
    reads = pyramid_structure_reads(_long_frame(111.5), book, _flat(1) + (bar,), config=CFG)
    assert reads.continuation_break is False


def test_no_continuation_break_when_bar_open_already_past_the_level_fresh_break_only():
    # open 115 is already ABOVE the only resistance 112 → its nearest overhead obstacle is None, so a
    # held break does NOT re-fire tick after tick.
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=113.0, high=117.0, close=116.0)  # open == 115
    reads = pyramid_structure_reads(_long_frame(116.0), book, _flat(1) + (bar,), config=CFG)
    assert reads.continuation_break is False


def test_continuation_break_fires_on_the_live_book_shape_where_a_held_break_is_support():
    """B6 감사 S1 잠금 (역전 사고의 라이브 형상): roles 는 build mark 대비로 배정되므로, 마크가
    돌파 레벨 *위에서 유지되는* 진짜 fresh break 프레임에서 그 레벨은 이미 SUPPORT 파티션에 있다.
    구 role-파티션 판독(``nearest_resistance``)은 이 프레임을 볼 수 없어 의도한 케이스가 dead 였고
    — 위쪽 수제 픽스처들은 레벨을 resistances 에 손으로 넣어 이 착시를 감췄다 — 발화하는 건
    "종가 위로 닫고 마크가 되밀린"(≥1 ATR 반납) 역전 케이스뿐이었다. role-agnostic 몸통 관통
    판정은 라이브 형상에서 발화한다."""
    # mark 113 위에서 유지 → 라이브 book 은 mid 112 를 SUPPORT 로 라벨한다 (수제 주입이 아니라 실배치 재현).
    book = _book(supports=(_hvn_support(110.0, 112.0, 114.0),))
    bar = _bar(low=108.0, high=114.0, close=113.0)  # open == 111 (below 112), close 113 (above)
    reads = pyramid_structure_reads(_long_frame(113.0), book, _flat(1) + (bar,), config=CFG)
    assert reads.continuation_break is True


def test_no_continuation_break_on_a_support_reclaim_freshness_screen():
    """grok S1 잠금 (reclaim FP): 직전 봉이 레벨 *위에서* 내려온(고가가 mid 위) 지지 재탈환은
    breakout continuation 이 아니라 retest-hold 증거 — 신선성 스크린이 발화를 막는다."""
    book = _book(supports=(_hvn_support(110.0, 112.0, 114.0),))
    prior = _bar(low=111.0, high=115.0, close=111.5)  # fell FROM above: high 115 > mid 112
    bar = _bar(low=108.0, high=114.0, close=113.0)    # open 111 < 112 < close 113 (body crossed)
    reads = pyramid_structure_reads(_long_frame(113.0), book, (prior, bar), config=CFG)
    assert reads.continuation_break is False


def test_no_continuation_break_when_the_mark_already_faded_back_through_the_level():
    """safety S2-3 잠금 (spike-and-fade): 몸통은 레벨을 관통해 닫혔지만 라이브 마크가 이미 레벨
    아래로 되밀림 — 실패한 돌파는 불타기 근거가 아니다(room 게이트 재진입 경로 차단)."""
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=108.0, high=114.0, close=113.0)  # open 111 < 112 < close 113
    reads = pyramid_structure_reads(_long_frame(110.0), book, _flat(1) + (bar,), config=CFG)
    assert reads.continuation_break is False


def test_no_continuation_break_without_a_prior_closed_bar_fail_closed():
    """신선성 판정 불가(봉 1개) = 리스크 증가 게이트는 fail-closed."""
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    bar = _bar(low=108.0, high=114.0, close=113.0)
    reads = pyramid_structure_reads(_long_frame(113.0), book, (bar,), config=CFG)
    assert reads.continuation_break is False


def test_continuation_break_short_mirror_on_the_live_book_shape():
    """SHORT 대칭: 마크가 깨진 지지 아래에서 유지 → 그 레벨은 RESISTANCE 로 재라벨 — 그래도 발화."""
    book = _book(resistances=(_hvn_resistance(86.0, 88.0, 90.0),))
    bar = _bar(low=85.0, high=92.0, close=87.0)  # open == 88.5 (above 88), close 87 (below)
    reads = pyramid_structure_reads(_short_frame(87.0), book, _flat(1) + (bar,), config=CFG)
    assert reads.continuation_break is True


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


# ===================== LV-1: 미판정 지평 ≠ 청명한 활주로 (fail-open 봉합) =====================
# C5' 이후 sub-fee 윈도는 노드를 하나도 발행하지 않는다. 그 상태에서 "전방 배리어 없음"을 그대로
# 청명으로 읽으면, 이 파일에서 유일하게 **부재가 허가로 바뀌는** 경로가 된다(리스크 증가 = 불타기).


def test_clear_runway_is_denied_and_flagged_when_a_window_abstained():
    # 전방 major 레벨 없음 + 어떤 윈도가 구조 abstain → 활주로는 "비었다"가 아니라 "못 봤다".
    book = _book(abstained=("3m",))
    reads = pyramid_structure_reads(_long_frame(113.0), book, _flat(16), config=CFG)
    assert reads.barrier_room_ok is False       # 리스크 증가는 긍정 판독이 있을 때만
    assert reads.barrier_room_unjudged is True  # "너무 가까움"이 아니라 "미판정"
    assert reads.forward_barrier is False
    # ...그러나 보호 레인은 조이지 않는다(측정된 근접이 아니므로) — quant REFUTE S2.
    assert reads.continuation_caution is False


def test_clear_runway_still_permits_when_no_window_abstained():
    # 과차단 금지 회귀: 판정 가능한 책에서 전방이 실제로 비어 있으면 예전 그대로 True.
    book = _book()
    reads = pyramid_structure_reads(_long_frame(113.0), book, _flat(16), config=CFG)
    assert reads.barrier_room_ok is True
    assert reads.barrier_room_unjudged is False
    assert reads.continuation_caution is False


def test_measured_room_governs_even_when_another_window_abstained():
    # abstain 은 "배리어를 못 찾은" tick 만 fail-close 한다. 실제로 찾은 tick 은 측정된 room 이 지배 —
    # 멀면 통과(과차단 금지), 가까우면 기존대로 차단, 둘 다 unjudged 가 아니다.
    far = _book(resistances=(_hvn_resistance(102.5, 103.0, 103.5),), abstained=("3m",))
    far_reads = pyramid_structure_reads(_long_frame(100.0), far, _flat(16), config=CFG)
    assert (far_reads.barrier_room_ok, far_reads.barrier_room_unjudged) == (True, False)
    assert far_reads.continuation_caution is False
    near = _book(resistances=(_hvn_resistance(100.5, 101.0, 101.5),), abstained=("3m",))
    near_reads = pyramid_structure_reads(_long_frame(100.0), near, _flat(16), config=CFG)
    assert (near_reads.barrier_room_ok, near_reads.barrier_room_unjudged) == (False, False)
    # 측정된 근접 = 보호 레인도 caution (트레일 WIDE 보류는 여기서만).
    assert near_reads.continuation_caution is True


def _slack(reads, config: PayoffConfig) -> float:
    """service.py 배선을 그대로 재현: 보호 레인은 ``continuation_caution`` 을 읽는다.

    실제 배선 자체(service.py 의 그 한 줄)는 end-to-end 로 잠긴다 —
    ``test_service_soft.test_an_abstained_micro_window_never_tightens_a_readable_runners_trail``.
    여기서는 reads 계약과 두 레인의 방향성만 본다.
    """
    return _runner_slack_mult(
        frozenset({Situation.TREND_ALIVE}),
        1.0,
        config,
        current_regime=MarketRegime.TREND,
        continuation_intact=not reads.continuation_caution,
    )


def test_unjudged_structure_blocks_the_pyramid_but_never_tightens_the_runner_trail():
    """전파 회귀 (quant REFUTE S2): 두 소비자의 fail-safe 방향이 반대다.

    미판정 활주로에서 **리스크 증가**(불타기)는 막아야 하지만, **보호**(러너 트레일)를 조이면 정보
    부재를 이유로 승자를 잘라 포획률 목표와 정반대가 된다. M3 한 윈도 abstain 이 H1 구조가 멀쩡한
    러너의 트레일을 좁히지 않는지까지 잠근다.
    """
    trail_config = PayoffConfig()
    abstained = pyramid_structure_reads(_long_frame(113.0), _book(abstained=("3m",)), _flat(16), config=CFG)
    judged = pyramid_structure_reads(_long_frame(113.0), _book(), _flat(16), config=CFG)

    # ① 05/08 리스크-증가 레인: service 가 넘기는 그대로 (adds.py 는 LevelBook 을 모른다).
    assert Situation.PYRAMID_PROOF_READY not in _situations(
        _pyramid(barrier_room_ok=abstained.barrier_room_ok)
    )
    assert Situation.PYRAMID_PROOF_READY in _situations(
        _pyramid(barrier_room_ok=judged.barrier_room_ok)
    )

    # ② 보호 레인: 미판정이어도 WIDE 유지 (판정 가능한 책과 같은 티어).
    assert _slack(abstained, trail_config) == pytest.approx(trail_config.trail_runner_slack_strong)
    assert _slack(judged, trail_config) == pytest.approx(trail_config.trail_runner_slack_strong)

    # ③ 반면 **측정된** 근접 배리어는 예전 그대로 WIDE 를 보류한다(회귀 잠금).
    near = _book(resistances=(_hvn_resistance(100.5, 101.0, 101.5),), abstained=("3m",))
    near_reads = pyramid_structure_reads(_long_frame(100.0), near, _flat(16), config=CFG)
    assert _slack(near_reads, trail_config) == pytest.approx(trail_config.trail_runner_slack)
    # 사용 불가 책(_NO_STRUCTURE)도 보수적 기본값(MID)을 유지한다 — 기존 거동 그대로.
    unusable = pyramid_structure_reads(
        _long_frame(113.0),
        _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),), quality=LevelBookQuality.UNUSABLE),
        _flat(16),
        config=CFG,
    )
    assert unusable.continuation_caution is True
    assert _slack(unusable, trail_config) == pytest.approx(trail_config.trail_runner_slack)


# ==================== S6 — retest structure band (positional-role read) ====================


def test_s6_structure_reads_expose_the_positional_band_behind_the_position():
    # The retest band = the nearest STRUCTURAL level behind the position via the SAME
    # positional-role query the trail anchors to (a reclaimed 구저항 arrives here already
    # role-flipped by the builder — F1 lock in test_book_query). SHORT mirrors; nothing behind
    # -> None.
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    reads = pyramid_structure_reads(
        _long_frame(110.0), book, (_bar(low=108.0, high=111.0, close=110.5),), config=CFG
    )
    assert reads.retest_level_band == (100.0, 104.0)
    short_book = _book(resistances=(_hvn_resistance(96.0, 98.0, 100.0),))
    short_reads = pyramid_structure_reads(
        _short_frame(90.0), short_book, (_bar(low=89.0, high=91.0, close=89.5),), config=CFG
    )
    assert short_reads.retest_level_band == (96.0, 100.0)
    empty = pyramid_structure_reads(
        _long_frame(110.0), _book(), (_bar(low=108.0, high=111.0, close=110.5),), config=CFG
    )
    assert empty.retest_level_band is None


# ============ M2-2 — the PULLBACK lane's room (structure BEHIND, not runway ahead) ============


def test_pullback_room_is_the_structure_behind_not_the_runway_ahead():
    """The SECONDARY (pullback scale-in) family must not be gated on the CONTINUATION runway.

    The two reads answer opposite questions — a breakout add needs room in FRONT, a pullback add
    needs a floor BEHIND — and this test pins that they can DISAGREE, which is the whole reason the
    field exists (531 live ``secondary_add_no_barrier_room`` refusals judged by the wrong yardstick).
    """
    bar = (_bar(low=108.0, high=111.0, close=110.5),)
    # A support behind and NO barrier ahead: both reads True (they agree here).
    both = pyramid_structure_reads(
        _long_frame(110.0), _book(supports=(_hvn_support(100.0, 102.0, 104.0),)), bar, config=CFG
    )
    assert both.pullback_room_ok is True
    assert both.barrier_room_ok is True
    # Clear runway ahead but NOTHING behind: the continuation read still says "room", the pullback
    # read says "no floor". This is the pair the SECONDARY lane used to read the wrong half of.
    airless = pyramid_structure_reads(_long_frame(110.0), _book(), bar, config=CFG)
    assert airless.barrier_room_ok is True
    assert airless.pullback_room_ok is False
    # Structure behind but a barrier RIGHT ahead: the mirror disagreement.
    boxed = pyramid_structure_reads(
        _long_frame(110.0),
        _book(
            supports=(_hvn_support(100.0, 102.0, 104.0),),
            resistances=(_hvn_resistance(110.2, 110.4, 110.6),),
        ),
        bar,
        config=CFG,
    )
    assert boxed.barrier_room_ok is False
    assert boxed.pullback_room_ok is True
    # SHORT mirror: "behind" is the nearest structural RESISTANCE above the mark.
    short_reads = pyramid_structure_reads(
        _short_frame(90.0),
        _book(resistances=(_hvn_resistance(96.0, 98.0, 100.0),)),
        (_bar(low=89.0, high=91.0, close=89.5),),
        config=CFG,
    )
    assert short_reads.pullback_room_ok is True
    # Fail-closed: an UNUSABLE book grants neither read.
    unusable = pyramid_structure_reads(
        _long_frame(110.0),
        _book(supports=(_hvn_support(100.0, 102.0, 104.0),), quality=LevelBookQuality.UNUSABLE),
        bar,
        config=CFG,
    )
    assert unusable.pullback_room_ok is False
