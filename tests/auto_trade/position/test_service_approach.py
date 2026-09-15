"""S3 전담팀 — approach-character wiring locks for ``run_manage_tick``.

Three contracts (설계 SSOT ``01_flow_V3/08_manage/DESIGN_POSITION_TEAM.md`` §3.4 · §8 S3):

1. **H1-only**: the organ reads ``htf_candles`` (H1), never ``candles`` (M3) — the study measured
   1h/daily discrimination at 69% vs ~31-35% intraday, so an M3-fed read is noise. Locked by the
   M3-blindness test: an M3 series that WOULD classify panic-break-aligned must not suppress.
2. **140-bar abstain**: fewer than 140 H1 bars -> the organ returns None -> missing -> the barrier
   rejection fires exactly as before S3 (판단 결측은 현행 거동이지 판단이 아니다).
3. **Suppression end to end**: a panic thesis-direction H1 approach suppresses the immediate bank
   through the full tick (no PROFIT_BARRIER_REJECTION among elected OR suppressed situations).
"""

from __future__ import annotations

from datetime import timedelta

from auto_trade.position.conviction import Conviction
from auto_trade.position.models import ManageAction, Situation
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.service import run_manage_tick
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side
from auto_trade.strategies.pattern_primitives import classify_approach_character

from tests.auto_trade.position.test_payoff import (
    WM,
    _book,
    _frame,
    _level,
    _position,
)
from auto_trade.structure.models import LevelKind, LevelRole

_NEUTRAL = Conviction(delta=0.0, n_groups=0)
_TTL = 300.0


def _hvn_resistance(lo, mid, hi):
    return _level(LevelRole.RESISTANCE, LevelKind.VPVR_HVN, lo, mid, hi, "1h")


def _panic_up_series(n_bars: int = 140, *, step_minutes: int = 60) -> tuple[CandleBar, ...]:
    """A closed-bar series the REAL organ classifies as panic-break-aligned for a LONG.

    Monotone rally (Wilder RSI -> 100 >= 70), the last 6 bars > +3% (sharp), last-bar volume 3x the
    prior-20 mean (>= 2x panic) -> approaching=resistance, character=panic, predicts=break,
    thesis_aligned=True for LONG. Self-verified by the asserting tests below, so a threshold drift
    in the organ can never silently rot this fixture into a different cell.
    """
    closes = []
    value = 100.0
    for i in range(n_bars):
        value += 0.5 if i < n_bars - 6 else 1.2  # last 6 bars ramp hard (> 3% of ~108)
        closes.append(value)
    bars = []
    for i, close in enumerate(closes):
        open_ = closes[i - 1] if i else 100.0
        close_time = WM - timedelta(minutes=step_minutes * (n_bars - 1 - i))
        bars.append(
            CandleBar(
                open_time=close_time - timedelta(minutes=step_minutes),
                close_time=close_time,
                open=open_,
                high=max(open_, close) + 0.1,
                low=min(open_, close) - 0.1,
                close=close,
                volume=30.0 if i == n_bars - 1 else 10.0,
            )
        )
    return tuple(bars)


def _rejection_bar(*, low: float, high: float, close: float) -> CandleBar:
    return CandleBar(
        open_time=WM - timedelta(minutes=3),
        close_time=WM,
        open=(low + high) / 2.0,
        high=high,
        low=low,
        close=close,
        volume=10.0,
    )


def _long_rejection_inputs():
    # LONG entry 100, mark 110; resistance mid=112; the last closed bar pierced (high 113) and
    # closed back below (111) -> the S3b rejection cell (fires without an approach read).
    frame = _frame(
        mark_price=110.0,
        position=_position(
            side=Side.LONG, entry_price=100.0, liquidation_guard_price=50.0
        ),
    )
    book = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    candles = (_rejection_bar(low=109.0, high=113.0, close=111.0),)
    return frame, book, candles


def _run(frame, book, candles, *, htf_candles=(), favorable_r=0.5):
    return run_manage_tick(
        frame,
        candles=candles,
        level_book=book,
        conviction=_NEUTRAL,
        config=PayoffConfig(),
        now=WM,
        directive_ttl_sec=_TTL,
        favorable_r=favorable_r,
        htf_candles=htf_candles,
        has_unknown_orders=False,
    )


def _fired(plan) -> bool:
    return (
        plan.decision.situation is Situation.PROFIT_BARRIER_REJECTION
        or Situation.PROFIT_BARRIER_REJECTION in plan.decision.suppressed_situations
    )


def test_fixture_is_the_panic_break_aligned_cell():
    # Self-verification: the H1 fixture really is the study's suppression cell for a LONG. If an
    # organ threshold moves, THIS assert fails loudly instead of the wiring tests passing vacuously.
    read = classify_approach_character(_panic_up_series(), Side.LONG)
    assert read is not None
    assert read.approaching == "resistance"
    assert read.character == "panic"
    assert read.predicts == "break"
    assert read.thesis_aligned is True


def test_baseline_rejection_fires_without_htf_candles():
    frame, book, candles = _long_rejection_inputs()
    plan = _run(frame, book, candles, htf_candles=())
    assert _fired(plan)
    assert plan.decision.action is ManageAction.TIGHTEN_STOP


def test_panic_h1_approach_suppresses_the_bank_end_to_end():
    frame, book, candles = _long_rejection_inputs()
    plan = _run(frame, book, candles, htf_candles=_panic_up_series())
    assert not _fired(plan)
    # The suppression leaves an audit trail on the plan (sensor-off REFUTE fix): the journal's only
    # durable trace of "a rejection happened but the judgment held the bank".
    assert plan.barrier_bank_suppressed is not None
    assert plan.barrier_bank_suppressed.startswith("panic|break|resistance|")


def test_unsuppressed_ticks_carry_no_suppression_audit():
    frame, book, candles = _long_rejection_inputs()
    plan = _run(frame, book, candles, htf_candles=())
    assert plan.barrier_bank_suppressed is None


def _panic_down_series(n_bars: int = 140) -> tuple[CandleBar, ...]:
    """The SHORT mirror: a monotone H1 selloff the REAL organ classifies panic-break-aligned.

    Falling closes (Wilder RSI -> 0 < 30), last 6 bars < -3% (sharp down -> approaching=support),
    last-bar volume 3x -> panic -> predicts=break -> post_dir=down -> thesis_aligned for SHORT.
    """
    closes = []
    value = 130.0
    for i in range(n_bars):
        value -= 0.5 if i < n_bars - 6 else 1.2
        closes.append(value)
    bars = []
    for i, close in enumerate(closes):
        open_ = closes[i - 1] if i else 130.0
        close_time = WM - timedelta(minutes=60 * (n_bars - 1 - i))
        bars.append(
            CandleBar(
                open_time=close_time - timedelta(minutes=60),
                close_time=close_time,
                open=open_,
                high=max(open_, close) + 0.1,
                low=min(open_, close) - 0.1,
                close=close,
                volume=30.0 if i == n_bars - 1 else 10.0,
            )
        )
    return tuple(bars)


def test_short_capitulation_suppresses_the_bank_end_to_end():
    # SHORT symmetry through the REAL organ (2-lens REFUTE: the unit tests use synthetic
    # ApproachCharacter fields; this locks the organ->service->classifier chain for support).
    read = classify_approach_character(_panic_down_series(), Side.SHORT)
    assert read is not None
    assert read.approaching == "support"
    assert read.predicts == "break"
    assert read.thesis_aligned is True
    frame = _frame(
        mark_price=90.0,
        position=_position(
            side=Side.SHORT, entry_price=100.0, liquidation_guard_price=150.0
        ),
    )
    book = _book(supports=(_level(LevelRole.SUPPORT, LevelKind.VPVR_HVN, 86.0, 88.0, 90.0, "1h"),))
    candles = (_rejection_bar(low=87.0, high=91.0, close=89.0),)
    baseline = _run(frame, book, candles, htf_candles=())
    assert _fired(baseline)
    plan = _run(frame, book, candles, htf_candles=_panic_down_series())
    assert not _fired(plan)
    assert plan.barrier_bank_suppressed is not None
    assert plan.barrier_bank_suppressed.startswith("panic|break|support|")


def test_app_htf_injection_default_is_locked_to_h1():
    # quant REFUTE F4 (latent coupling): the organ's H1 grounding rests on the app's
    # ``reversal_htf_timeframe`` DEFAULT — a REVERSAL-named dial. Lock the default so a reversal
    # tuning change can never silently re-base the approach organ off its study TF; changing this
    # deliberately requires updating BOTH consumers (and this test names them).
    import inspect

    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.market_data.models import Timeframe

    sig = inspect.signature(ManageExecutionPipeline.__init__)
    assert sig.parameters["reversal_htf_timeframe"].default is Timeframe.H1


def test_observed_rejection_withholds_the_wide_trail_tier_even_when_suppressed():
    # safety REFUTE S2: the trail's structure caution keys on the OBSERVATION, so an
    # approach-suppressed bank can never widen the runner trail to the strong tier.
    from auto_trade.position.service import _runner_slack_mult
    from auto_trade.market_data.models import MarketRegime

    cfg = PayoffConfig()
    runner = frozenset({Situation.TREND_ALIVE})
    wide = _runner_slack_mult(
        runner, 1.0, cfg, current_regime=MarketRegime.TREND, continuation_intact=True
    )
    assert wide == cfg.trail_runner_slack_strong
    held = _runner_slack_mult(
        runner,
        1.0,
        cfg,
        current_regime=MarketRegime.TREND,
        continuation_intact=True,
        barrier_rejection_observed=True,
    )
    assert held == cfg.trail_runner_slack


def test_fewer_than_140_h1_bars_abstains_and_keeps_the_bank():
    frame, book, candles = _long_rejection_inputs()
    short_series = _panic_up_series()[-139:]  # one short of the RSI14 warm-up contract
    assert classify_approach_character(short_series, Side.LONG) is None
    plan = _run(frame, book, candles, htf_candles=short_series)
    assert _fired(plan)


def test_m3_candles_never_feed_the_organ():
    # 🔴 H1-only lock (§3.4): craft the MANAGE-cadence series itself as a panic-classifying rally
    # whose LAST bar is still the rejection bar. If the implementation ever fed ``candles`` to the
    # organ, this tick would suppress; the H1 read is absent, so it must fire.
    frame, book, _ = _long_rejection_inputs()
    # A 140-bar M3 rally ending in the rejection bar itself: a long slow prefix then a 5-bar
    # thrust), final close 111 after piercing 113 — the LAST bar is a genuine rejection at the
    # resistance mid=112 while the SERIES still classifies panic-break-aligned (6-bar speed
    # (111-103)/103 = +7.8% sharp, RSI ~83, last-bar volume 3x).
    closes = [95.0 + 0.05 * (i + 1) for i in range(134)]  # -> 101.7
    closes += [101.7 + 2.4 * (i + 1) for i in range(5)]  # -> 113.7
    closes.append(111.0)
    m3_panic = []
    n = len(closes)
    for i, close in enumerate(closes):
        open_ = closes[i - 1] if i else 95.0
        close_time = WM - timedelta(minutes=3 * (n - 1 - i))
        is_last = i == n - 1
        m3_panic.append(
            CandleBar(
                open_time=close_time - timedelta(minutes=3),
                close_time=close_time,
                open=open_,
                high=max(open_, close) + 0.1,  # last bar: 114.1 >= level 112 > close 111 (pierced)
                low=min(open_, close) - 0.1,
                close=close,
                volume=30.0 if is_last else 10.0,
            )
        )
    book_hi = _book(resistances=(_hvn_resistance(110.0, 112.0, 114.0),))
    read_if_fed = classify_approach_character(tuple(m3_panic), Side.LONG)
    assert read_if_fed is not None and read_if_fed.predicts == "break"
    assert read_if_fed.thesis_aligned is True  # would suppress IF the wiring fed M3
    plan = _run(frame, book_hi, tuple(m3_panic), htf_candles=())
    assert _fired(plan)  # fired -> proves candles (M3) are not consumed by the organ


# ==================== S4 — barrier winner floor in charter units (F6) ====================


def test_s4_barrier_winner_floor_scales_with_the_charter():
    # F6 barrier_bank: the bank's winner floor is the book RATIO (0.3 = 0.6 x proof 0.5) applied to
    # the POSITION's own proof bar. A tight-stop birth (kappa 0.5 -> proof x1.6 -> floor 0.48)
    # must NOT bank a 0.4R "winner" that the flat book floor (0.3) would have banked; a charterless
    # position keeps the book floor byte-identically.
    from tests.auto_trade.position.test_charter_thresholds import _tight

    frame, book, candles = _long_rejection_inputs()
    assert _fired(_run(frame, book, candles, favorable_r=0.4))  # book floor 0.3 <= 0.4
    chartered = _frame(
        mark_price=110.0,
        position=_position(
            side=Side.LONG,
            entry_price=100.0,
            liquidation_guard_price=50.0,
            charter=_tight(),
        ),
    )
    scaled = _run(chartered, book, candles, favorable_r=0.4)
    assert not _fired(scaled)  # 0.4 < 0.48 scaled floor -> not a winner in ITS unit system
    assert scaled.barrier_bank_suppressed is None  # a non-winner abstain, not a judgment
    # ...and the SAME chartered position with real proof banks as usual (ratio, not a raise-only).
    assert _fired(_run(chartered, book, candles, favorable_r=0.8))
