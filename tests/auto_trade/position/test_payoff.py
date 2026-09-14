"""Pure payoff calculators (Goal.md §6 winner/loser asymmetry, plan.md MF3).

The runner trail is *structure-anchored by construction*: it can only propose a
stop derived from a confirmed swing pivot or a VPVR major level — an isolated
k×ATR trail path does not exist in the code (V2 anti-idea that killed winners).
ATR is a noise buffer only, scaled continuously by soft conviction. BE is
suppressed for the first ``min_bars_before_breakeven`` bars (V2 bar-0 BE that
gave back MFE). All three are pure functions of already-read values.
"""

from __future__ import annotations

import inspect
import math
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
from auto_trade.position.conviction import Conviction
from auto_trade.position.payoff import (
    STOP_ABSTAIN_BELOW_PROOF,
    campaign_breakeven_price,
    STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT,
    STOP_ABSTAIN_FLOOR_UNUSABLE,
    STOP_ABSTAIN_NO_ANCHOR,
    STOP_ABSTAIN_NO_IMPROVEMENT,
    STOP_ABSTAIN_PEAK_UNAVAILABLE,
    STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE,
    STOP_ABSTAIN_RUNG_PRESERVED,
    STOP_CANDIDATE_ACCEPTED,
    PayoffConfig,
    StopCandidateOutcome,
    breakeven_stop,
    breakeven_stop_outcome,
    net_breakeven_price,
    noise_floored_stop_outcome,
    rung_preserving_stop_outcome,
    runner_trail_stop,
    runner_trail_stop_outcome,
    stop_at_or_beyond,
    tp1_scaleout_fraction,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side

BASE = datetime(2026, 7, 1, tzinfo=timezone.utc)
WM = datetime(2026, 7, 1, 5, 0, tzinfo=timezone.utc)
CFG = PayoffConfig(atr_period=2, swing_pivot_k=1)


# ---------------------------------------------------------------- builders


def _bar(index: int, low: float, high: float) -> CandleBar:
    mid = (low + high) / 2.0
    return CandleBar(
        open_time=BASE + timedelta(hours=index),
        close_time=BASE + timedelta(hours=index + 1),
        open=mid,
        high=high,
        low=low,
        close=mid,
        volume=10.0,
    )


def _swing_candles():
    # k=1 confirmed swing low at price 104 (index 3); newest bar unconfirmed.
    lows = [106.0, 105.0, 107.0, 104.0, 108.0]
    return tuple(_bar(i, low, low + 2.0) for i, low in enumerate(lows))


def _flat_rising_candles(width: float = 30.0):
    # Strictly rising lows -> no confirmed swing pivots; wide range -> ATR == width.
    lows = [100.0, 101.0, 102.0, 103.0, 104.0]
    return tuple(_bar(i, low, low + width) for i, low in enumerate(lows))


def _flat_falling_candles(width: float = 30.0):
    # Strictly falling highs -> no confirmed swing pivots (SHORT dual of rising).
    highs = [110.0, 109.0, 108.0, 107.0, 106.0]
    return tuple(_bar(i, high - width, high) for i, high in enumerate(highs))


def _short_swing_candles():
    # k=1 confirmed swing high at price 107 (index 3); newest bar unconfirmed.
    highs = [104.0, 106.0, 103.0, 107.0, 105.0]
    return tuple(_bar(i, high - 2.0, high) for i, high in enumerate(highs))


def _degenerate_flat_candles():
    # Perfectly flat OHLC -> every true range is 0 -> ATR degenerates to 0 -> None.
    return tuple(_bar(i, 100.0, 100.0) for i in range(6))


def _prov(timeframe: str = "1h"):
    return LevelProvenance(
        source="vpvr",
        timeframe=timeframe,
        observed_at=WM,
        confirmed_at=WM,
        input_frame_id="frame-lvl",
    )


def _level(
    role: LevelRole, kind: LevelKind, lo: float, mid: float, hi: float, timeframe: str = "1h"
) -> Level:
    return Level(
        id=f"lvl-{role.value}-{timeframe}-{lo}",
        symbol="BTCUSDT",
        role=role,
        kind=kind,
        lo=lo,
        mid=mid,
        hi=hi,
        base_strength=0.8,
        uncertainty=0.1,
        evidence=LevelEvidence(),
        provenance=(_prov(timeframe),),
    )


def _book(
    *, supports=(), resistances=(), quality=LevelBookQuality.VALID, abstained=()
) -> LevelBook:
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-lvl",
        as_of=WM,
        watermark=WM,
        config_fingerprint="fp",
        supports=tuple(supports),
        resistances=tuple(resistances),
        nodes=(),
        quality=quality,
        structure_abstained_timeframes=tuple(abstained),
    )


def _position(**overrides) -> PositionSnapshot:
    base = dict(
        position_id="pos-1",
        position_version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
    )
    base.update(overrides)
    return PositionSnapshot(**base)


def _frame(*, mark_price=110.0, position=None) -> ManageFrame:
    return ManageFrame(
        frame_id="frame-1",
        observed_at=WM,
        mark_price=mark_price,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position if position is not None else _position(),
    )


def _conv(delta: float) -> Conviction:
    return Conviction(delta=delta, n_groups=1)


def _hvn_support(lo, mid, hi, timeframe: str = "1h"):
    return _level(LevelRole.SUPPORT, LevelKind.VPVR_HVN, lo, mid, hi, timeframe)


# ------------------------------------------------------------- config guard


def test_payoff_config_defaults_are_valid():
    cfg = PayoffConfig()
    assert cfg.atr_period == 14
    assert cfg.conviction_buffer_min < cfg.conviction_buffer_max


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(atr_period=0),
        dict(atr_period=True),
        dict(swing_pivot_k=0),
        dict(trail_atr_buffer_mult=0.0),
        dict(trail_atr_buffer_mult=-1.0),
        dict(conviction_buffer_min=1.4, conviction_buffer_max=0.6),  # min >= max
        dict(conviction_buffer_min=0.0),  # non-positive
        dict(conviction_buffer_max=float("inf")),
        dict(min_seconds_before_breakeven=0),
        dict(min_seconds_before_breakeven=179),  # U9-c: 관리 봉 1개보다 짧은 초
        dict(tp1_scaleout_min=0.6, tp1_scaleout_base=0.5),  # min > base
        dict(tp1_scaleout_base=0.8, tp1_scaleout_max=0.7),  # base > max
        dict(tp1_scaleout_min=0.0),  # min <= 0
        dict(tp1_scaleout_max=1.0),  # max >= 1
    ],
)
def test_payoff_config_rejects_invalid(kwargs):
    with pytest.raises(ValueError):
        PayoffConfig(**kwargs)


@pytest.mark.parametrize(
    "field",
    [
        "trail_atr_buffer_mult",
        "conviction_buffer_min",
        "conviction_buffer_max",
        "breakeven_min_r",
        "tp1_scaleout_base",
        "tp1_scaleout_min",
        "tp1_scaleout_max",
    ],
)
def test_payoff_config_rejects_bool_on_float_fields(field):
    # bool is an int subclass: True == 1.0 would silently leak through a bare
    # isfinite/positivity check, so every float field must reject it explicitly (F7).
    with pytest.raises(ValueError):
        PayoffConfig(**{field: True})


def test_payoff_config_rejects_atr_period_below_two():
    # atr_period must satisfy the wilder_atr contract (>= 2) so the config can never
    # accept a value the organ rejects at runtime (F3 coherence).
    with pytest.raises(ValueError):
        PayoffConfig(atr_period=1)


# -------------------------------------------------------------- trail: anchors


def test_trail_vpvr_major_anchor_only():
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    # ATR = 30 (flat-rising), delta 0 -> scale 1.0 -> buffer = 30*0.5*1.0 = 15.
    result = runner_trail_stop(_frame(), book, _flat_rising_candles(), _conv(0.0), CFG)
    assert result == pytest.approx(100.0 - 15.0)


def test_trail_vpvr_poc_on_the_sr_surface_is_no_longer_major():
    # B6 이월 판정 (2026-07-28): POC 는 nodes 전용이다 — 생산자는 POC 에 S/R role 을 주지 않고
    # (levels/book.py), 소비자 집합(_MAJOR_ANCHOR_KINDS)도 더는 POC 를 선언하지 않는다(사문
    # 정직화 — 근거는 payoff.py 선언 주석). 합성으로 S/R 표면에 올린 POC-kind 레벨은 무시되고,
    # 다른 앵커가 없으면 트레일은 정직하게 기권한다. (구 테스트는 생산자가 만들 수 없는
    # POC+SUPPORT 상태로 죽은 경로를 "수용"으로 잠그고 있었다.)
    poc = _level(LevelRole.SUPPORT, LevelKind.VPVR_POC, 100.0, 102.0, 104.0)
    result = runner_trail_stop(_frame(), _book(supports=(poc,)), _flat_rising_candles(), _conv(0.0), CFG)
    assert result is None


def test_trail_swing_anchor_only():
    # Hand-computed: swing-low anchor = 104; TRs on _swing_candles = [2,3,4,5];
    # Wilder ATR(2) = 4.125; scale(delta=0) = 1.0; buffer = 4.125*0.5*1.0 = 2.0625;
    # candidate = 104 - 2.0625 = 101.9375.
    result = runner_trail_stop(_frame(), _book(), _swing_candles(), _conv(0.0), CFG)
    assert result == pytest.approx(101.9375)


def test_trail_selects_max_anchor_across_swing_and_vpvr():
    # Same candles + conviction -> buffer cancels; only the anchor differs.
    swing_only = runner_trail_stop(_frame(), _book(), _swing_candles(), _conv(0.0), CFG)
    both = runner_trail_stop(
        _frame(),
        _book(supports=(_hvn_support(105.0, 106.0, 107.0),)),
        _swing_candles(),
        _conv(0.0),
        CFG,
    )
    # swing anchor 104 vs vpvr lo 105 -> max = 105 -> stop is exactly 1.0 higher.
    assert both - swing_only == pytest.approx(1.0)
    assert both > swing_only


def test_trail_non_major_support_is_ignored():
    # A SWING-kind support is not a major anchor; with no candle swing -> abstain.
    swing_support = _level(LevelRole.SUPPORT, LevelKind.SWING, 100.0, 102.0, 104.0)
    result = runner_trail_stop(
        _frame(), _book(supports=(swing_support,)), _flat_rising_candles(), _conv(0.0), CFG
    )
    assert result is None


def test_trail_runner_slack_loosens_the_stop():
    # S2 (2026-07-24): a confirmed-runner slack widens the ATR buffer so the trail sits FURTHER
    # from the mark (looser), giving a live winner room. Same swing anchor 104, ATR(2)=4.125,
    # conviction 0 (scale 1.0): base buffer 4.125*0.5*1.0=2.0625 -> stop 101.9375; slack 1.5 ->
    # buffer 3.09375 -> stop 100.90625 (1.03125 lower = looser for a LONG).
    base = runner_trail_stop(_frame(), _book(), _swing_candles(), _conv(0.0), CFG)
    slacked = runner_trail_stop(
        _frame(), _book(), _swing_candles(), _conv(0.0), CFG, runner_slack_mult=1.5
    )
    assert base == pytest.approx(101.9375)
    assert slacked == pytest.approx(100.90625)
    assert slacked < base  # looser (further below mark) for a LONG winner


def test_trail_runner_slack_default_is_byte_identical():
    # runner_slack_mult=1.0 (the default) reproduces the pre-S2 trail exactly.
    default = runner_trail_stop(_frame(), _book(), _swing_candles(), _conv(0.0), CFG)
    explicit_one = runner_trail_stop(
        _frame(), _book(), _swing_candles(), _conv(0.0), CFG, runner_slack_mult=1.0
    )
    assert default == explicit_one == pytest.approx(101.9375)


def test_trail_runner_slack_below_one_is_clamped_to_no_slack():
    # Boundary guard (2-lens review): a slack < 1.0 would TIGHTEN a winner — neutralize it to 1.0.
    base = runner_trail_stop(_frame(), _book(), _swing_candles(), _conv(0.0), CFG)
    clamped = runner_trail_stop(
        _frame(), _book(), _swing_candles(), _conv(0.0), CFG, runner_slack_mult=0.5
    )
    assert clamped == base == pytest.approx(101.9375)  # 0.5 treated as 1.0, not a tighter stop


def test_trail_no_structure_anchor_returns_none_even_with_valid_atr():
    # Valid ATR exists but there is neither a swing pivot nor a VPVR major:
    # the isolated k×ATR trail path must not exist (anti-idea).
    result = runner_trail_stop(_frame(), _book(), _flat_rising_candles(), _conv(0.0), CFG)
    assert result is None


def test_trail_picks_nearest_major_past_a_minor():
    # A minor (SWING-kind) support sits nearer than a VPVR major. The trail must NOT
    # give up on the major just because the nearest support is minor (F4): the query
    # filters to majors so the HVN beyond the minor is adopted.
    minor = _level(LevelRole.SUPPORT, LevelKind.SWING, 107.0, 108.0, 109.0)
    hvn = _hvn_support(100.0, 102.0, 104.0)
    book = _book(supports=(minor, hvn))
    result = runner_trail_stop(_frame(), book, _flat_rising_candles(), _conv(0.0), CFG)
    # HVN lo 100 - buffer 15 = 85 (minor at 107..109 is ignored as an anchor).
    assert result == pytest.approx(85.0)


def test_trail_deep_broken_swing_does_not_loosen_below_major():
    # grok F5 repro: a deep stale swing low (50) plus a tight VPVR major (lo 99).
    # max-anchor selection keeps the stop on the tighter major, so a broken deep
    # structure never drags the protective stop down to 50.
    lows = [60.0, 50.0, 60.0, 80.0, 100.0, 108.0]
    candles = tuple(_bar(i, low, low + 2.0) for i, low in enumerate(lows))
    swing_only = runner_trail_stop(_frame(), _book(), candles, _conv(0.0), CFG)
    with_major = runner_trail_stop(
        _frame(), _book(supports=(_hvn_support(99.0, 100.0, 101.0),)), candles, _conv(0.0), CFG
    )
    assert swing_only is not None and with_major is not None
    # anchor 50 vs 99 -> difference is exactly 49 (buffer cancels); major is tighter.
    assert with_major - swing_only == pytest.approx(49.0)
    assert with_major > swing_only


def test_trail_flat_market_atr_degenerates_to_none():
    # A zero-volatility (flat) series yields ATR 0, which is not a usable buffer:
    # wilder_atr returns None, so the trail abstains rather than sitting the stop
    # exactly on structure with no noise buffer (F3).
    book = _book(supports=(_hvn_support(90.0, 95.0, 99.0),))
    assert runner_trail_stop(_frame(), book, _degenerate_flat_candles(), _conv(0.0), CFG) is None


# --------------------------------------------------------- trail: SHORT paths


def _short_frame(*, mark_price, current_stop=None):
    return _frame(
        mark_price=mark_price,
        position=_position(side=Side.SHORT, entry_price=200.0, current_stop=current_stop),
    )


def test_trail_short_swing_anchor_only():
    # SHORT swing-high anchor at 107, no resistance in book -> stop above mark.
    result = runner_trail_stop(_short_frame(mark_price=100.0), _book(), _short_swing_candles(), _conv(0.0), CFG)
    assert result is not None
    assert result > 107.0  # anchor + positive buffer
    assert result > 100.0  # protective side (above mark)


def test_trail_short_no_retreat_only_tightens():
    # SHORT: resistance HVN hi 104 + buffer 15 -> candidate 119.
    book = _book(resistances=(_level(LevelRole.RESISTANCE, LevelKind.VPVR_HVN, 100.0, 102.0, 104.0),))
    candles = _flat_falling_candles()
    # current_stop already tighter (110 < 119) -> proposing 119 is a retreat -> None.
    assert runner_trail_stop(_short_frame(mark_price=90.0, current_stop=110.0), book, candles, _conv(0.0), CFG) is None
    # current_stop looser (130 > 119) -> tightening accepted.
    assert runner_trail_stop(
        _short_frame(mark_price=90.0, current_stop=130.0), book, candles, _conv(0.0), CFG
    ) == pytest.approx(119.0)


# ------------------------------------------------------------- trail: guards


def test_trail_unusable_book_abstains():
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),), quality=LevelBookQuality.UNUSABLE)
    assert runner_trail_stop(_frame(), book, _flat_rising_candles(), _conv(0.0), CFG) is None


def test_trail_atr_uncomputable_abstains():
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    short_candles = _flat_rising_candles()[:2]  # need atr_period+1 = 3 bars
    assert runner_trail_stop(_frame(), book, short_candles, _conv(0.0), CFG) is None


def test_trail_zero_open_quantity_abstains():
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    frame = _frame(position=_position(open_quantity=0.0))
    assert runner_trail_stop(frame, book, _flat_rising_candles(), _conv(0.0), CFG) is None


def test_trail_positivity_guard_returns_none():
    # anchor lo=5, buffer=15 -> candidate = -10 <= 0 -> abstain.
    book = _book(supports=(_hvn_support(5.0, 8.0, 10.0),))
    assert runner_trail_stop(_frame(), book, _flat_rising_candles(), _conv(0.0), CFG) is None


def test_trail_no_retreat_only_improves():
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    candles = _flat_rising_candles()
    # candidate == 85. current_stop already tighter (95) -> no improvement -> None.
    blocked = _frame(position=_position(current_stop=95.0))
    assert runner_trail_stop(blocked, book, candles, _conv(0.0), CFG) is None
    # current_stop looser (50) -> improvement accepted.
    improved = _frame(position=_position(current_stop=50.0))
    assert runner_trail_stop(improved, book, candles, _conv(0.0), CFG) == pytest.approx(85.0)


def test_trail_conviction_monotonic_higher_delta_gives_more_room():
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    candles = _flat_rising_candles()
    low = runner_trail_stop(_frame(), book, candles, _conv(-1.0), CFG)
    high = runner_trail_stop(_frame(), book, candles, _conv(1.0), CFG)
    # buffer_min 0.6 -> 100 - 30*0.5*0.6 = 91 ; buffer_max 1.4 -> 100 - 21 = 79.
    assert low == pytest.approx(91.0)
    assert high == pytest.approx(79.0)
    assert high < low  # more conviction -> lower long stop -> more room to run


# -------------------------------------------------------- trail: LONG/SHORT mirror


def _reflect_candle(bar: CandleBar, r: float) -> CandleBar:
    return CandleBar(
        open_time=bar.open_time,
        close_time=bar.close_time,
        open=2 * r - bar.open,
        high=2 * r - bar.low,
        low=2 * r - bar.high,
        close=2 * r - bar.close,
        volume=bar.volume,
    )


def test_trail_long_short_mirror_symmetry():
    r = 200.0
    delta = 0.3
    long_book = _book(supports=(_hvn_support(105.0, 106.0, 107.0),))
    long_frame = _frame(mark_price=110.0, position=_position(side=Side.LONG, entry_price=100.0))
    long_candles = _swing_candles()
    long_stop = runner_trail_stop(long_frame, long_book, long_candles, _conv(delta), CFG)

    short_candles = tuple(_reflect_candle(bar, r) for bar in long_candles)
    short_res = _level(
        LevelRole.RESISTANCE, LevelKind.VPVR_HVN, 2 * r - 107.0, 2 * r - 106.0, 2 * r - 105.0
    )
    short_book = _book(resistances=(short_res,))
    short_frame = _frame(
        mark_price=2 * r - 110.0,
        position=_position(side=Side.SHORT, entry_price=2 * r - 100.0),
    )
    short_stop = runner_trail_stop(short_frame, short_book, short_candles, _conv(delta), CFG)

    assert long_stop is not None and short_stop is not None
    assert short_stop == pytest.approx(2 * r - long_stop)


# ---------------------------------------------------------------- breakeven


def test_breakeven_candidate_has_no_elapsed_time_gate():
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    assert breakeven_stop(frame, 0, CFG) == breakeven_stop(frame, None, CFG)
    assert breakeven_stop(frame, 0, CFG) == pytest.approx(net_breakeven_price(Side.LONG, 100.0, CFG))


def test_breakeven_at_min_bars_returns_net_be_for_long_winner():
    # #3 net-BE: entry 100 x (1+f)/(1-f) with one-way cost f = 0.0005 -> 100.10005 (FEE-1 exact
    # solution at the 2026-07-26 taker rate; risk-free after both legs, not raw entry).
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    assert breakeven_stop(frame, CFG.min_bars_before_breakeven, CFG) == pytest.approx(
        100.1000500250125, abs=1e-9
    )


def test_breakeven_none_when_unrealized_loss():
    frame = _frame(mark_price=95.0, position=_position(entry_price=100.0))
    assert breakeven_stop(frame, CFG.min_bars_before_breakeven, CFG) is None


def test_breakeven_none_when_stop_already_at_or_above_net_be():
    # #3 net-BE = 100.10005. A stop AT/above net-BE = no move; a stop BELOW (incl. raw entry 100) IS
    # improved.
    net_be = net_breakeven_price(Side.LONG, 100.0, CFG)
    at = _frame(mark_price=110.0, position=_position(entry_price=100.0, current_stop=net_be))
    assert breakeven_stop(at, CFG.min_bars_before_breakeven, CFG) is None
    above = _frame(mark_price=110.0, position=_position(entry_price=100.0, current_stop=101.0))
    assert breakeven_stop(above, CFG.min_bars_before_breakeven, CFG) is None
    below = _frame(mark_price=110.0, position=_position(entry_price=100.0, current_stop=100.0))
    assert breakeven_stop(below, CFG.min_bars_before_breakeven, CFG) == pytest.approx(
        100.1000500250125, abs=1e-9
    )


def test_breakeven_short_mirror():
    # #3 net-BE SHORT: entry 100 x (1-f)/(1+f) = 99.90005 (stop below entry on the profit side).
    frame = _frame(mark_price=90.0, position=_position(side=Side.SHORT, entry_price=100.0))
    assert breakeven_stop(frame, CFG.min_bars_before_breakeven, CFG) == pytest.approx(
        99.90004997501251, abs=1e-9
    )
    # short with unrealized loss (mark above entry) -> None
    loss = _frame(mark_price=105.0, position=_position(side=Side.SHORT, entry_price=100.0))
    assert breakeven_stop(loss, CFG.min_bars_before_breakeven, CFG) is None


def test_breakeven_negative_bars_raises():
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    with pytest.raises(ValueError):
        breakeven_stop(frame, -1, CFG)


def test_breakeven_zero_open_quantity_abstains():
    # A flat position (nothing left to protect) must not propose a breakeven move (F2).
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0, open_quantity=0.0))
    assert breakeven_stop(frame, CFG.min_bars_before_breakeven, CFG) is None


# ------------------------------------------------- F10 net-BE line (single SSOT)


def test_net_breakeven_price_is_the_line_the_breakeven_stop_moves_to():
    # The fact that decides "already breakeven" and the producer that MOVES the stop must read ONE
    # line. Locking the producer to this function is what makes that true (F10).
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    assert net_breakeven_price(Side.LONG, 100.0, CFG) == pytest.approx(
        100.1000500250125, abs=1e-9
    )
    assert net_breakeven_price(Side.SHORT, 100.0, CFG) == pytest.approx(
        99.90004997501251, abs=1e-9
    )
    assert breakeven_stop(frame, CFG.min_bars_before_breakeven, CFG) == pytest.approx(
        net_breakeven_price(Side.LONG, 100.0, CFG)
    )


def test_the_breakeven_boundary_uses_one_tolerant_predicate_on_both_sides():
    # S2 latent coupling: the FACT ("already breakeven?") and the PRODUCER ("does the move improve?")
    # must answer the same at the boundary. A stop one ulp off the recomputed line (a float round trip
    # through the store) previously made the fact say "not yet" and the producer say "no improvement"
    # — the lane would propose and reject the same level on every tick forever.
    line = net_breakeven_price(Side.LONG, 100.0, CFG)
    one_ulp_below = math.nextafter(line, 0.0)
    assert one_ulp_below < line  # a strict > / >= would call this "not yet at breakeven"
    assert stop_at_or_beyond(Side.LONG, one_ulp_below, line) is True
    assert stop_at_or_beyond(Side.LONG, line, line) is True
    # SHORT mirror.
    short_line = net_breakeven_price(Side.SHORT, 100.0, CFG)
    assert stop_at_or_beyond(Side.SHORT, math.nextafter(short_line, 1e9), short_line) is True
    # The tolerance is a float-representation band ONLY: a real price gap still reads as "not there".
    assert stop_at_or_beyond(Side.LONG, line - 0.01, line) is False
    assert stop_at_or_beyond(Side.SHORT, short_line + 0.01, short_line) is False
    # And the producer agrees with the predicate at that same ulp (one SSOT, no dual comparison).
    frame = _frame(
        mark_price=110.0, position=_position(entry_price=100.0, current_stop=one_ulp_below)
    )
    outcome = breakeven_stop_outcome(frame, CFG.min_bars_before_breakeven, CFG)
    assert outcome.stop is None and outcome.reason == STOP_ABSTAIN_NO_IMPROVEMENT


def test_net_breakeven_price_tracks_the_configured_fee():
    doubled = PayoffConfig(round_trip_fee_fraction=0.0016)
    assert net_breakeven_price(Side.LONG, 100.0, doubled) == pytest.approx(
        100.16012810248198, abs=1e-9
    )
    assert net_breakeven_price(Side.SHORT, 100.0, doubled) == pytest.approx(
        99.84012789768187, abs=1e-9
    )


# ------------------------------------------------- FEE-1: exact BE + latency cost


def _round_trip_net(side: Side, entry: float, exit_price: float, *, fee: float, latency: float):
    """Net P&L per unit under the SAME cost model ``execute.shadow`` charges.

    The shadow fill moves the transacted price against us by ``latency`` on BOTH legs and then
    charges ``fee`` on the resulting notional (``simulate_aggressive_fill``: price x adverse
    multiplier, ``fee_quote = notional x taker_fee_rate``). Reproducing it here — instead of
    reusing the production formula — is the point: it is an INDEPENDENT check that a position
    closed exactly on the net-BE line does not book a loss.
    """
    if side is Side.LONG:
        entry_fill = entry * (1.0 + latency)
        exit_fill = exit_price * (1.0 - latency)
        gross = exit_fill - entry_fill
    else:
        entry_fill = entry * (1.0 - latency)
        exit_fill = exit_price * (1.0 + latency)
        gross = entry_fill - exit_fill
    return gross - fee * (entry_fill + exit_fill)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_exiting_on_the_net_be_line_does_not_lose_money(side: Side) -> None:
    """회귀: net-BE 청산이 실제 체결 모델에서 >= 0 이어야 한다 (FEE-1).

    구식 1차 근사(``entry x (1 ± 2f)``)는 LONG 에서 이 조건을 **체계적으로 위반**했다 — 우리에게
    불리한 부호. 아래 두 번째 단언이 그 회귀를 못박는다.
    """
    fee, latency = 0.0005, 0.0001  # taker 0.05%, 지연 1bp (양 레그)
    config = PayoffConfig(
        round_trip_fee_fraction=fee * 2, round_trip_cost_fraction=fee * 2 + latency * 2
    )
    entry = 100.0
    line = net_breakeven_price(side, entry, config)

    assert _round_trip_net(side, entry, line, fee=fee, latency=latency) >= 0.0

    # ① 결함 A (지배적): 수수료만 계상한 선은 지연만큼 확정 손실이었다 — 0.2% 스톱 기준 ~0.10R.
    fee_only = PayoffConfig(round_trip_fee_fraction=fee * 2)
    fee_only_line = net_breakeven_price(side, entry, fee_only)
    fee_only_net = _round_trip_net(side, entry, fee_only_line, fee=fee, latency=latency)
    assert fee_only_net < 0.0
    assert abs(fee_only_net) / (entry * 0.002) == pytest.approx(0.10, abs=0.01)

    # ② 결함 B (작지만 부호가 우리에게 불리): 1차 근사 ``entry x (1 + round_trip)`` 는 LONG 에서
    #    참 BE 아래에 선을 놓았다. 크기는 작다 — 크게 말하지 않고 부호만 못박는다.
    round_trip = config.round_trip_cost()
    legacy = entry * (1.0 + round_trip) if side is Side.LONG else entry * (1.0 - round_trip)
    legacy_net = _round_trip_net(side, entry, legacy, fee=fee, latency=latency)
    if side is Side.LONG:
        assert legacy_net < 0.0
        assert line > legacy
    else:
        # SHORT 는 근사가 과보수(선이 더 멀리) 였다 — 정확식이 선을 진입가 쪽으로 되돌린다.
        assert legacy_net > 0.0
        assert line > legacy


def test_net_be_prices_cost_not_fee_alone() -> None:
    """지연이 주입되면 BE 선이 수수료-only 선보다 멀어진다(그리고 그만큼만 멀어진다)."""
    fee_only = PayoffConfig(round_trip_fee_fraction=0.0010)
    with_latency = PayoffConfig(
        round_trip_fee_fraction=0.0010, round_trip_cost_fraction=0.0012
    )
    assert fee_only.round_trip_cost() == pytest.approx(0.0010)  # 미주입 = 수수료로 degrade
    assert with_latency.round_trip_cost() == pytest.approx(0.0012)

    assert net_breakeven_price(Side.LONG, 100.0, with_latency) > net_breakeven_price(
        Side.LONG, 100.0, fee_only
    )
    assert net_breakeven_price(Side.SHORT, 100.0, with_latency) < net_breakeven_price(
        Side.SHORT, 100.0, fee_only
    )
    assert net_breakeven_price(Side.LONG, 100.0, with_latency) == pytest.approx(
        100.0 * 1.0006 / 0.9994, abs=1e-9
    )


def test_zero_cost_makes_the_line_the_entry_and_the_two_sides_symmetric() -> None:
    """f=0 경계: 근사식과 정확식이 일치하고 LONG/SHORT 가 정확히 대칭이다."""
    free = PayoffConfig(round_trip_fee_fraction=1e-12)
    assert net_breakeven_price(Side.LONG, 100.0, free) == pytest.approx(100.0, abs=1e-9)
    assert net_breakeven_price(Side.SHORT, 100.0, free) == pytest.approx(100.0, abs=1e-9)
    # 대칭: 유한 비용에서도 두 선은 진입가를 중심으로 곱셈적으로 대칭이다 (LONG x SHORT = entry^2).
    long_line = net_breakeven_price(Side.LONG, 100.0, CFG)
    short_line = net_breakeven_price(Side.SHORT, 100.0, CFG)
    assert long_line * short_line == pytest.approx(100.0 * 100.0, abs=1e-9)


def test_cost_below_fee_is_refused() -> None:
    # 비용 < 수수료 = 배선 오류(지연은 음수일 수 없다). 조용히 클램프하지 않고 부팅에서 죽는다.
    with pytest.raises(ValueError, match="round_trip_cost_fraction"):
        PayoffConfig(round_trip_fee_fraction=0.0010, round_trip_cost_fraction=0.0009)
    with pytest.raises(ValueError, match="round_trip_cost_fraction"):
        PayoffConfig(round_trip_cost_fraction=0.0)


# --------------------------------------- F8 attributed abstains (4 codes, no bucketing)


def test_stop_candidate_outcome_rejects_incoherent_pairs():
    # A present stop with an abstain code (or an absent stop marked accepted) would let a caller
    # journal a lie; the type refuses to construct.
    with pytest.raises(ValueError):
        StopCandidateOutcome(100.0, STOP_ABSTAIN_NO_ANCHOR)
    with pytest.raises(ValueError):
        StopCandidateOutcome(None, STOP_CANDIDATE_ACCEPTED)
    with pytest.raises(ValueError):
        StopCandidateOutcome(None, "  ")


def test_trail_outcome_reports_no_anchor_and_no_improvement_distinctly():
    # (1) unusable book + no pivots -> nothing to anchor on.
    unusable = runner_trail_stop_outcome(
        _frame(), _book(quality=LevelBookQuality.UNUSABLE), _flat_rising_candles(), _conv(0.0), CFG
    )
    assert unusable.stop is None and unusable.reason == STOP_ABSTAIN_NO_ANCHOR
    # (2) a level WAS computed (anchor 100 - buffer 15 = 85) but the recorded stop is already
    # tighter -> no-retreat, a DIFFERENT state that used to collapse into the same bucket.
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    blocked = runner_trail_stop_outcome(
        _frame(position=_position(current_stop=90.0)), book, _flat_rising_candles(), _conv(0.0), CFG
    )
    assert blocked.stop is None and blocked.reason == STOP_ABSTAIN_NO_IMPROVEMENT
    accepted = runner_trail_stop_outcome(
        _frame(position=_position(current_stop=80.0)), book, _flat_rising_candles(), _conv(0.0), CFG
    )
    assert accepted.stop == pytest.approx(85.0)
    assert accepted.reason == STOP_CANDIDATE_ACCEPTED


def test_breakeven_outcome_separates_unearned_from_non_improving():
    winner = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    newborn = breakeven_stop_outcome(winner, 0, CFG)
    assert newborn.stop is not None and newborn.reason == STOP_CANDIDATE_ACCEPTED
    # mark still short of the net-BE line -> not earned yet (NOT "no anchor").
    unearned = breakeven_stop_outcome(
        _frame(mark_price=100.04, position=_position(entry_price=100.0)),
        CFG.min_bars_before_breakeven,
        CFG,
    )
    assert unearned.stop is None and unearned.reason == STOP_ABSTAIN_BELOW_PROOF
    already = breakeven_stop_outcome(
        _frame(
            mark_price=110.0,
            position=_position(
                entry_price=100.0, current_stop=net_breakeven_price(Side.LONG, 100.0, CFG)
            ),
        ),
        CFG.min_bars_before_breakeven,
        CFG,
    )
    assert already.stop is None and already.reason == STOP_ABSTAIN_NO_IMPROVEMENT
    flat = breakeven_stop_outcome(
        _frame(mark_price=110.0, position=_position(entry_price=100.0, open_quantity=0.0)),
        CFG.min_bars_before_breakeven,
        CFG,
    )
    assert flat.stop is None and flat.reason == STOP_ABSTAIN_NO_ANCHOR


def test_noise_floor_outcome_separates_an_unmeasurable_peak_from_a_young_one():
    # S3 census split: "measured but too young" (self-resolving) vs "no R denominator at all" (a data
    # defect that never resolves) must not share a bucket.
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0, current_stop=80.0))
    # M1-1: the bar this stage reads is the TRAIL's own ``trail_proof_r``, not the shared
    # ``min_proven_r`` (the pyramid / signal-scale bar). The census split being locked here is
    # unchanged — only the number the gate compares against moved.
    unproven = noise_floored_stop_outcome(
        frame, _flat_rising_candles(), CFG, 85.0, CFG.trail_proof_r - 0.01
    )
    assert unproven.stop is None and unproven.reason == STOP_ABSTAIN_BELOW_PROOF
    for unmeasurable in (None, float("nan"), float("inf")):
        missing_peak = noise_floored_stop_outcome(
            frame, _flat_rising_candles(), CFG, 85.0, unmeasurable
        )
        assert missing_peak.stop is None
        assert missing_peak.reason == STOP_ABSTAIN_PEAK_UNAVAILABLE
    proven = noise_floored_stop_outcome(
        frame, _flat_rising_candles(), CFG, 85.0, CFG.trail_proof_r
    )
    assert proven.stop == pytest.approx(85.0) and proven.reason == STOP_CANDIDATE_ACCEPTED
    # proven, but the CLAMPED candidate does not improve on the recorded stop -> the FLOOR is the
    # binding constraint (RUN-1 stage split: NOT the producer's ``no_improvement``, which would send
    # the reader looking at the structure anchor instead of at the fee/ATR floor).
    tight = _frame(mark_price=110.0, position=_position(entry_price=100.0, current_stop=90.0))
    stale = noise_floored_stop_outcome(tight, _flat_rising_candles(), CFG, 85.0, 2.0)
    assert stale.stop is None and stale.reason == STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT
    assert stale.reason != STOP_ABSTAIN_NO_IMPROVEMENT


def test_noise_floor_outcome_reports_a_degenerate_clamp_as_a_floor_defect():
    # RUN-1: the clamp itself produced an unusable level (the floor is wider than the mark, so
    # ``mark - floor`` is not a price). That is a DATA defect owned by THIS stage, not the producer's
    # (normal, self-resolving) "no structural anchor" — a census that merged them would hide a
    # permanently pinned stop inside a benign bucket. ATR 30 vs a mark of 1.0 forces it.
    # (The sibling ``floor is None`` branch — an unusable mark — is defensive only: ManageFrame's own
    # validator already refuses a non-finite/non-positive mark_price.)
    penny = _frame(mark_price=1.0, position=_position(entry_price=100.0, current_stop=0.5))
    outcome = noise_floored_stop_outcome(penny, _flat_rising_candles(), CFG, 0.9, 2.0)
    assert outcome.stop is None and outcome.reason == STOP_ABSTAIN_FLOOR_UNUSABLE
    assert outcome.reason != STOP_ABSTAIN_NO_ANCHOR


def test_rung_preserving_outcome_attributes_the_cap():
    # No rung planned -> pass-through (accepted).
    free = rung_preserving_stop_outcome(Side.LONG, 98.0, 90.0, False, 96.0)
    assert free.stop == pytest.approx(98.0) and free.reason == STOP_CANDIDATE_ACCEPTED
    # Rung planned: the stop may rise only to the invalidation.
    capped = rung_preserving_stop_outcome(Side.LONG, 98.0, 90.0, True, 96.0)
    assert capped.stop == pytest.approx(96.0) and capped.reason == STOP_CANDIDATE_ACCEPTED
    # Capped level no longer improves -> the CAP is what blocked the advance. Self-resolving: the
    # hold ends when the rung fills or retires.
    blocked = rung_preserving_stop_outcome(Side.LONG, 98.0, 96.0, True, 96.0)
    assert blocked.stop is None and blocked.reason == STOP_ABSTAIN_RUNG_PRESERVED
    # RUN-1 split: no invalidation to prove the raise clears the fill zone is a DIFFERENT state —
    # the cap could not be computed at all, so the stop is pinned until that data appears.
    unprovable = rung_preserving_stop_outcome(Side.LONG, 98.0, 90.0, True, None)
    assert unprovable.stop is None and unprovable.reason == STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE
    assert unprovable.reason != STOP_ABSTAIN_RUNG_PRESERVED
    # A degenerate cap is the same unmeasurable state.
    degenerate = rung_preserving_stop_outcome(Side.LONG, 98.0, 90.0, True, -1.0)
    assert degenerate.stop is None
    assert degenerate.reason == STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE


def test_every_stage_owns_a_distinct_abstain_code():
    # The whole point of the RUN-1 split: no two STAGES may share a string, or the census cannot say
    # which one blocked the advance (and the remedies differ — anchor vs floor vs cap vs data).
    codes = (
        STOP_ABSTAIN_BELOW_PROOF,
        STOP_ABSTAIN_PEAK_UNAVAILABLE,
        STOP_ABSTAIN_NO_ANCHOR,
        STOP_ABSTAIN_NO_IMPROVEMENT,
        STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT,
        STOP_ABSTAIN_FLOOR_UNUSABLE,
        STOP_ABSTAIN_RUNG_PRESERVED,
        STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE,
    )
    assert len(set(codes)) == len(codes)
    assert STOP_CANDIDATE_ACCEPTED not in codes


def test_plain_stop_functions_stay_thin_wrappers_over_the_outcomes():
    # The Optional[float] API must never drift from the attributed one (single computation).
    book = _book(supports=(_hvn_support(100.0, 102.0, 104.0),))
    frame = _frame(position=_position(current_stop=80.0))
    assert runner_trail_stop(frame, book, _flat_rising_candles(), _conv(0.0), CFG) == (
        runner_trail_stop_outcome(frame, book, _flat_rising_candles(), _conv(0.0), CFG).stop
    )
    winner = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    assert breakeven_stop(winner, CFG.min_bars_before_breakeven, CFG) == (
        breakeven_stop_outcome(winner, CFG.min_bars_before_breakeven, CFG).stop
    )


# ------------------------------------------------------------ tp1 scaleout


def test_tp1_scaleout_boundary_points():
    # S10: the judge scalar is the caller's degree (outlook conformance, conviction delta fallback).
    assert tp1_scaleout_fraction(-1.0, CFG) == pytest.approx(CFG.tp1_scaleout_max)
    assert tp1_scaleout_fraction(0.0, CFG) == pytest.approx(CFG.tp1_scaleout_base)
    assert tp1_scaleout_fraction(1.0, CFG) == pytest.approx(CFG.tp1_scaleout_min)


def test_tp1_scaleout_monotonic_decreasing_in_degree():
    degrees = [-1.0, -0.5, 0.0, 0.5, 1.0]
    fractions = [tp1_scaleout_fraction(d, CFG) for d in degrees]
    assert all(a >= b for a, b in zip(fractions, fractions[1:]))


def test_tp1_scaleout_defensive_clamp_on_out_of_band_degree():
    # The payoff clamp is defense-in-depth: a corrupt degree can never escape [min, max].
    assert tp1_scaleout_fraction(5.0, CFG) == pytest.approx(CFG.tp1_scaleout_min)
    assert tp1_scaleout_fraction(-5.0, CFG) == pytest.approx(CFG.tp1_scaleout_max)


# ------------------------------------- trail: 구조 타임프레임 필터 (2026-07-26)


def test_trail_ignores_a_micro_timeframe_vpvr_anchor():
    # 결함 재현: 3m HVN 은 kind 상 major(VPVR_HVN)라 옛 코드는 트레일 앵커로 채택했다.
    # 실측 라이브 북에서 3m 노드는 마크에서 0.05~0.10% — 스톱을 수수료 노이즈 안쪽으로 끌어올린다.
    micro = _hvn_support(100.0, 102.0, 104.0, timeframe="3m")
    assert runner_trail_stop(
        _frame(), _book(supports=(micro,)), _flat_rising_candles(), _conv(0.0), CFG
    ) is None  # 캔들 스윙도 없음 -> 앵커 0개 -> 기권(ATR-only 폴백 없음)


def test_trail_micro_anchor_never_beats_the_structural_one():
    # 3m 노드(105)가 1h 노드(100)보다 높아도 트레일은 1h 만 본다 — 스톱이 덜 올라간다(=덜 털린다).
    structural_only = runner_trail_stop(
        _frame(),
        _book(supports=(_hvn_support(100.0, 102.0, 104.0),)),
        _flat_rising_candles(),
        _conv(0.0),
        CFG,
    )
    with_micro = runner_trail_stop(
        _frame(),
        _book(
            supports=(
                _hvn_support(100.0, 102.0, 104.0),
                _hvn_support(105.0, 106.0, 107.0, timeframe="3m"),
            )
        ),
        _flat_rising_candles(),
        _conv(0.0),
        CFG,
    )
    assert with_micro == pytest.approx(structural_only)


def test_trail_still_accepts_a_slower_than_floor_anchor():
    # 필터가 구조 레벨까지 잡아먹으면 트레일 자체가 죽는다 — 4h 는 그대로 통과해야 한다.
    result = runner_trail_stop(
        _frame(),
        _book(supports=(_hvn_support(100.0, 102.0, 104.0, timeframe="4h"),)),
        _flat_rising_candles(),
        _conv(0.0),
        CFG,
    )
    assert result == pytest.approx(100.0 - 15.0)


def test_structural_filter_can_only_loosen_the_trail_never_tighten_it():
    """안전 불변식: TF 필터는 앵커 집합에서 원소를 **빼기만** 한다.

    LONG 후보 = ``max(anchors) - buffer``, SHORT 후보 = ``min(anchors) + buffer``.
    집합에서 원소를 빼면 max 는 오르지 못하고 min 은 내리지 못한다 → 필터가 만든 스톱은
    **항상 필터 없는 스톱보다 같거나 느슨**하다. 즉 이 변경은 스톱을 조이는 방향으로는
    절대 움직이지 않는다(no-retreat CAS 가 별도로 이완 자체를 막으므로, 이미 올라간 스톱은
    이 변경으로 내려가지도 않는다 — 새 후보가 개선이 아니면 ``runner_trail_stop`` 이 기권한다).
    """
    micro_high = _hvn_support(105.0, 106.0, 107.0, timeframe="3m")   # 더 높은(=더 타이트한) 앵커
    structural = _hvn_support(100.0, 102.0, 104.0, timeframe="1h")
    filtered = runner_trail_stop(
        _frame(), _book(supports=(structural, micro_high)), _flat_rising_candles(), _conv(0.0), CFG
    )
    # 대조군: 같은 책을 필터가 없었을 때의 앵커(3m 105)로 계산한 값 = 100.0 대신 105.0 기준
    unfiltered_equivalent = 105.0 - 15.0
    assert filtered == pytest.approx(100.0 - 15.0)
    assert filtered < unfiltered_equivalent  # 필터가 스톱을 더 아래(=느슨)로 둔다


def test_short_trail_filter_also_only_loosens():
    micro_low = _level(LevelRole.RESISTANCE, LevelKind.VPVR_HVN, 94.0, 95.0, 96.0, "3m")
    structural = _level(LevelRole.RESISTANCE, LevelKind.VPVR_HVN, 104.0, 106.0, 108.0, "1h")
    frame = _frame(mark_price=90.0, position=_position(side=Side.SHORT, entry_price=100.0))
    filtered = runner_trail_stop(
        frame, _book(resistances=(structural, micro_low)), _flat_rising_candles(), _conv(0.0), CFG
    )
    assert filtered is not None
    # SHORT 는 min(anchors)+buffer. 3m(hi 96)이 빠지면서 앵커가 1h(hi 108)로 올라간다 = 더 느슨.
    assert filtered > 96.0


# ── U2-3: 캠페인 현금 본절선 (수수료·펀딩·부분청산을 본 두 번째 BE) ─────────────


#: A cost model small enough that the arithmetic below is the CASH equation itself rather than the
#: cash equation plus a fee term. ``round_trip_fee_fraction`` must be positive (a zero cost is not a
#: configurable state), so this is the smallest honest stand-in for "ignore the cost for a moment".
COSTLESS = PayoffConfig(atr_period=2, swing_pivot_k=1, round_trip_fee_fraction=1e-12)


def test_campaign_breakeven_prices_the_settled_cash_the_per_unit_line_cannot_see():
    """1 unit left at an average entry of 100, +10 banked on a partial, 1 paid in funding.

    The campaign is whole at 91: it is already 9 quote ahead, so the remaining unit may give back 9
    before the whole trade nets zero. ``net_breakeven_price`` cannot say that — it prices ONE unit
    against its own entry and sees neither the realized slice nor the funding — so it answers ~100,
    roughly a full 9 quote above where the campaign actually breaks even.
    """
    campaign = campaign_breakeven_price(
        Side.LONG,
        remaining_quantity=1.0,
        average_entry_price=100.0,
        settled_net_cash=10.0 - 1.0,
        config=COSTLESS,
    )

    assert campaign == pytest.approx(91.0)
    assert net_breakeven_price(Side.LONG, 100.0, COSTLESS) == pytest.approx(100.0)
    # The whole gap IS the settled balance, not a rounding artefact.
    assert net_breakeven_price(Side.LONG, 100.0, COSTLESS) - campaign == pytest.approx(9.0)


def test_campaign_breakeven_charges_the_exit_leg_by_quantity():
    """The cost term scales with what is left to liquidate, not with a per-unit constant."""
    one_way = CFG.round_trip_cost() / 2.0
    for quantity in (0.5, 1.0, 7.0):
        line = campaign_breakeven_price(
            Side.LONG,
            remaining_quantity=quantity,
            average_entry_price=100.0,
            settled_net_cash=9.0,
            config=CFG,
        )
        assert line == pytest.approx(
            (quantity * 100.0 - 9.0) / (quantity * (1.0 - one_way))
        )
        # Leaving really does cost money, so the campaign line sits above the costless solution.
        assert line > (quantity * 100.0 - 9.0) / quantity


def test_campaign_breakeven_is_long_short_symmetric():
    """Mirror the side and the line mirrors about the average entry."""
    long_line = campaign_breakeven_price(
        Side.LONG,
        remaining_quantity=2.0,
        average_entry_price=100.0,
        settled_net_cash=9.0,
        config=COSTLESS,
    )
    short_line = campaign_breakeven_price(
        Side.SHORT,
        remaining_quantity=2.0,
        average_entry_price=100.0,
        settled_net_cash=9.0,
        config=COSTLESS,
    )

    assert long_line == pytest.approx(100.0 - 4.5)   # 9 quote spread over 2 units
    assert short_line == pytest.approx(100.0 + 4.5)
    assert (long_line + short_line) / 2.0 == pytest.approx(100.0)


def test_campaign_breakeven_reads_funding_received_and_funding_paid_with_one_sign():
    """Funding is signed settled cash: received lowers a long's line, paid raises it."""
    received = campaign_breakeven_price(
        Side.LONG,
        remaining_quantity=1.0,
        average_entry_price=100.0,
        settled_net_cash=2.0,
        config=COSTLESS,
    )
    paid = campaign_breakeven_price(
        Side.LONG,
        remaining_quantity=1.0,
        average_entry_price=100.0,
        settled_net_cash=-2.0,
        config=COSTLESS,
    )

    assert received == pytest.approx(98.0)
    assert paid == pytest.approx(102.0)


def test_campaign_breakeven_matches_the_per_unit_line_when_only_the_entry_leg_is_settled():
    """Coherence: with nothing realized and nothing funded, the two lines are the SAME price.

    A virgin position's only settled cash is what the entry leg cost, so feeding exactly that makes
    the campaign equation collapse onto ``E(1+f)/(1-f)`` — the existing net-BE line. The two
    functions answer different questions but they are not two different theories of cost.
    """
    one_way = CFG.round_trip_cost() / 2.0
    entry_cost = 3.0 * 100.0 * one_way

    campaign = campaign_breakeven_price(
        Side.LONG,
        remaining_quantity=3.0,
        average_entry_price=100.0,
        settled_net_cash=-entry_cost,
        config=CFG,
    )

    assert campaign == pytest.approx(net_breakeven_price(Side.LONG, 100.0, CFG))


def test_projected_funding_is_a_scenario_input_and_defaults_to_settled_facts_only():
    """A forecast may shift the scenario line; it may never be laundered into settled cash."""
    settled = campaign_breakeven_price(
        Side.LONG,
        remaining_quantity=1.0,
        average_entry_price=100.0,
        settled_net_cash=9.0,
        config=COSTLESS,
    )
    scenario = campaign_breakeven_price(
        Side.LONG,
        remaining_quantity=1.0,
        average_entry_price=100.0,
        settled_net_cash=9.0,
        projected_funding_cash=-1.0,
        config=COSTLESS,
    )

    assert settled == pytest.approx(91.0)          # default 0.0 = settled facts only
    assert scenario == pytest.approx(92.0)         # an expected 1 quote of funding to pay
    assert scenario != settled


@pytest.mark.parametrize(
    "kwargs",
    [
        {"remaining_quantity": 0.0},                      # nothing left to price
        {"remaining_quantity": -1.0},
        {"average_entry_price": 0.0},
        {"remaining_quantity": float("nan")},
        {"settled_net_cash": float("inf")},
        {"settled_net_cash": True},                       # bool is not a cash amount
        {"projected_funding_cash": float("nan")},
    ],
)
def test_campaign_breakeven_refuses_instead_of_fabricating_a_price(kwargs):
    base = dict(
        remaining_quantity=1.0,
        average_entry_price=100.0,
        settled_net_cash=9.0,
        config=COSTLESS,
    )
    assert campaign_breakeven_price(Side.LONG, **{**base, **kwargs}) is None


def test_campaign_breakeven_is_not_wired_into_any_stop_producer():
    """A settled-cash line below the per-unit line would RETREAT a protective stop.

    ``manage/stops.enforce_no_retreat`` clamps a proposal against the stop already standing, so a
    lower line could not pull an existing stop back — but it could suppress the BE upgrade
    entirely, and the honest guard is simply not to feed it to a stop producer at all. This test
    locks that: the campaign line is an exposed measurement, not a stop input.
    """
    import auto_trade.position.payoff as payoff_module
    import auto_trade.position.stops as stops_module

    for source in (
        inspect.getsource(payoff_module.breakeven_stop_outcome),
        inspect.getsource(payoff_module.runner_trail_stop_outcome),
        inspect.getsource(payoff_module.noise_floored_stop_outcome),
        inspect.getsource(stops_module),
    ):
        assert "campaign_breakeven_price" not in source


# ── U15: 구조가 본절을 증명하면 스톱은 최악이어도 본절 (2026-09-14 원장 추적) ──────────────
#
# 실측 결함: 트레일의 노이즈 버퍼는 ATR 단위인데 잠가야 할 것은 R 단위(= 태생 스톱 거리)다. 라이브
# kappa(=S/ATR) 중앙 1.33 이라 강러너 티어 버퍼(0.5×1.4×3.0 = 2.1 ATR)가 포지션이 감수한 리스크
# 전체보다 넓다 → ``anchor - buffer`` 가 진입 아래로 떨어져, 구조는 수익권인데 스톱은 영원히 손실권을
# 래칫했다. give-back 패자 18건 중 16건이 본절선에 산술적으로 도달 불가였다(U15 audit §2).


def _giveback_geometry_config() -> PayoffConfig:
    """라이브 give-back 국면 재현: 버퍼가 앵커-진입 간격보다 넓은 강러너 티어."""
    return PayoffConfig(atr_period=2, swing_pivot_k=1)


def _expected_buffer(candles, cfg: PayoffConfig, *, delta: float, slack: float) -> float:
    """생산자와 같은 식으로 버퍼를 재계산 — 매직넘버 대신 계약을 검증한다."""
    from auto_trade.market_data.indicators import wilder_atr

    atr = wilder_atr(candles, cfg.atr_period)
    assert atr is not None
    scale = cfg.conviction_buffer_min + (delta + 1.0) / 2.0 * (
        cfg.conviction_buffer_max - cfg.conviction_buffer_min
    )
    return atr * cfg.trail_atr_buffer_mult * scale * slack


def test_giveback_repro_structure_beyond_breakeven_no_longer_ratchets_into_a_loss() -> None:
    """재현 → 수리: 확정 스윙(104)이 본절 위인데 2.1 ATR 버퍼가 후보를 진입 아래(99.8)로 밀던 국면.

    ATR=2.0, 강러너 slack 3.0, conviction +1(스케일 1.4) → 버퍼 4.2. 구 거동은 104-4.2=99.8 =
    진입 100 아래 = 손실 잠금. 이제는 앵커 자체가 본절선을 넘었으므로 후보가 본절선에서 바닥친다.
    """
    cfg = _giveback_geometry_config()
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    net_be = net_breakeven_price(Side.LONG, 100.0, cfg)

    outcome = runner_trail_stop_outcome(
        frame, _book(), _swing_candles(), _conv(1.0), cfg, runner_slack_mult=3.0
    )

    assert outcome.reason == STOP_CANDIDATE_ACCEPTED
    # 구 거동이었다면 99.8 — 진입 아래.
    assert outcome.stop == pytest.approx(net_be)
    assert outcome.stop > 100.0, "본절선은 진입보다 수수료만큼 위"


def test_the_breakeven_floor_only_applies_when_the_ANCHOR_itself_cleared_it() -> None:
    """앵커가 아직 본절 아래면 아무것도 바뀌지 않는다 — 구조가 증명하지 않은 본절은 잠그지 않는다."""
    cfg = _giveback_geometry_config()
    # 진입 106 → 본절선 ~106.1, 확정 스윙 저점은 104 = 본절 아래.
    frame = _frame(mark_price=110.0, position=_position(entry_price=106.0))
    candles = _swing_candles()
    assert 104.0 < net_breakeven_price(Side.LONG, 106.0, cfg), "앵커가 본절 아래인 국면"

    outcome = runner_trail_stop_outcome(
        frame, _book(), candles, _conv(0.0), cfg, runner_slack_mult=1.0
    )

    buffer = _expected_buffer(candles, cfg, delta=0.0, slack=1.0)
    assert outcome.stop == pytest.approx(104.0 - buffer)  # anchor - buffer, 손 안 댐


def test_the_breakeven_floor_never_loosens_a_tighter_candidate() -> None:
    """후보가 이미 본절보다 타이트하면 그대로 — max/min 은 보호 방향으로만 움직인다."""
    cfg = _giveback_geometry_config()
    frame = _frame(mark_price=110.0, position=_position(entry_price=100.0))
    candles = _swing_candles()

    outcome = runner_trail_stop_outcome(
        frame, _book(), candles, _conv(0.0), cfg, runner_slack_mult=1.0
    )

    buffer = _expected_buffer(candles, cfg, delta=0.0, slack=1.0)
    # 이미 본절선 위인 후보 → 바닥이 no-op 이어야 한다(느슨하게 내려가지 않는다).
    assert outcome.stop == pytest.approx(104.0 - buffer)
    assert outcome.stop > net_breakeven_price(Side.LONG, 100.0, cfg)


def test_the_breakeven_floor_mirrors_for_a_short() -> None:
    """SHORT 대칭: 확정 스윙 고점(107)이 본절 아래면 후보는 본절선에서 천장친다."""
    cfg = _giveback_geometry_config()
    frame = _frame(
        mark_price=100.0, position=_position(side=Side.SHORT, entry_price=110.0)
    )
    net_be = net_breakeven_price(Side.SHORT, 110.0, cfg)

    outcome = runner_trail_stop_outcome(
        frame, _book(), _short_swing_candles(), _conv(1.0), cfg, runner_slack_mult=3.0
    )

    assert outcome.reason == STOP_CANDIDATE_ACCEPTED
    assert outcome.stop == pytest.approx(net_be)
    assert outcome.stop < 110.0


def test_the_breakeven_floor_still_respects_no_retreat() -> None:
    """NO-RETREAT 불변: 본절 바닥이 기존 스톱보다 나쁘면 개선 아님으로 abstain 한다."""
    cfg = _giveback_geometry_config()
    net_be = net_breakeven_price(Side.LONG, 100.0, cfg)
    frame = _frame(
        mark_price=110.0,
        position=_position(entry_price=100.0, current_stop=net_be + 1.0),
    )

    outcome = runner_trail_stop_outcome(
        frame, _book(), _swing_candles(), _conv(1.0), cfg, runner_slack_mult=3.0
    )

    assert outcome.stop is None
    assert outcome.reason == STOP_ABSTAIN_NO_IMPROVEMENT
