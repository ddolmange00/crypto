"""Slice 42i-h pure P2 detectors: ADVERSE_LIQUIDITY_SHIFT / REVERSAL_EVIDENCE.

Each test drives one detector through a fire/abstain boundary, the missing-input abstain
(결측=발화 없음), LONG/SHORT symmetry (side is applied INSIDE the detector), the confluence-count
gate (ADVERSE >= 2 flow factors, REVERSAL all 3 heterogeneous categories), and the winner-protecting
"a single candle / a 2-category confluence never fires REVERSAL" discipline.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.manage.flow_facts import (
    AdverseFlowConfig,
    FlowReads,
    ReversalConfig,
    bar_flow_evidence,
    classify_adverse_situation,
    classify_reversal_situation,
)
from auto_trade.observe.indicators import build_bar_flow_facts
from auto_trade.manage.models import Priority, Situation
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.manage.priority import _POLICY
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)
_ADVERSE = AdverseFlowConfig()
_REVERSAL = ReversalConfig()


def _position(*, side: Side = Side.LONG) -> PositionSnapshot:
    return PositionSnapshot(
        position_id="pos-1",
        position_version=3,
        symbol="BTCUSDT",
        side=side,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scenario-1",
        leg_id="leg-1",
    )


def _frame(*, side: Side = Side.LONG) -> ManageFrame:
    position = _position(side=side)
    return ManageFrame(
        frame_id="frame-1",
        observed_at=NOW,
        mark_price=100.0,
        kill_exit_required=False,
        protected_quantity=position.open_quantity,
        position=position,
    )


def _bar(idx: int, o: float, h: float, low: float, c: float, vol: float) -> CandleBar:
    open_time = NOW - timedelta(hours=30 - idx)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(hours=1),
        open=o,
        high=h,
        low=low,
        close=c,
        volume=vol,
    )


def _bearish_reversal_htf(*, last_volume: float = 300.0, filler_volume: float = 100.0):
    """25 HTF bars: 22 flat filler + a bull bar + a bearish-engulfing trigger on expanded volume.

    ``directional_reversal_pattern(.., Side.SHORT)`` fires on the engulfing (bearish reversal against a
    LONG); the last bar's volume >> the prior mean satisfies the expansion gate.
    """
    bars = [_bar(i, 100.0, 100.5, 99.5, 100.0, filler_volume) for i in range(23)]
    bars.append(_bar(23, 100.0, 104.5, 99.8, 104.0, filler_volume))  # bull body 100->104
    bars.append(_bar(24, 105.0, 105.2, 98.5, 99.0, last_volume))  # bear engulfs: open>=104, close<=100
    return bars


def _bullish_reversal_htf(*, last_volume: float = 300.0, filler_volume: float = 100.0):
    """Mirror of :func:`_bearish_reversal_htf` — a bullish engulfing (reversal against a SHORT)."""
    bars = [_bar(i, 100.0, 100.5, 99.5, 100.0, filler_volume) for i in range(23)]
    bars.append(_bar(23, 104.0, 104.2, 99.6, 100.0, filler_volume))  # bear body 104->100
    bars.append(_bar(24, 99.0, 105.5, 98.8, 105.0, last_volume))  # bull engulfs: open<=100, close>=104
    return bars


def _situations(facts):
    return {fact.situation for fact in facts}


# ----------------------------------------------------------------- ADVERSE


def _adverse(frame, **reads):
    return classify_adverse_situation(
        frame, flow_reads=FlowReads(**reads), config=_ADVERSE
    )


def test_adverse_fires_on_two_flow_factors_long() -> None:
    # (a) OI unwind: z=-3 <= -2.5 AND price down (adverse for long). (b) taker flip: selling run 4 >= 3
    # AND z=-2 <= -1.5. -> 2 factors -> ADVERSE.
    facts = _adverse(
        _frame(),
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
        taker_ratio_run_signed=-4,
        taker_ratio_z=-2.0,
    )
    assert _situations(facts) == {Situation.ADVERSE_LIQUIDITY_SHIFT}


def test_adverse_abstains_on_single_flow_factor() -> None:
    # Only OI unwind fires (taker inputs absent) -> 1 factor < 2 -> abstain.
    facts = _adverse(_frame(), oi_delta_z=-3.0, price_change_frac=-0.01)
    assert facts == ()


def test_adverse_abstains_when_all_reads_missing() -> None:
    assert classify_adverse_situation(_frame(), flow_reads=FlowReads(), config=_ADVERSE) == ()


def test_adverse_oi_needs_price_adverse_not_just_unwind() -> None:
    # OI unwinding but price moving FAVORABLY (up for a long) is not adverse -> factor (a) does not fire;
    # with only the taker factor left it is 1 < 2 -> abstain.
    facts = _adverse(
        _frame(),
        oi_delta_z=-3.0,
        price_change_frac=+0.01,  # favorable for a long -> not adverse
        taker_ratio_run_signed=-4,
        taker_ratio_z=-2.0,
    )
    assert facts == ()


def test_adverse_funding_crowding_factor_long() -> None:
    # (c) funding crowding: rank 0.97 >= 0.95 (long crowded) AND price adverse; plus (a) OI unwind -> 2.
    facts = _adverse(
        _frame(),
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
        funding_pct_rank=0.97,
    )
    assert _situations(facts) == {Situation.ADVERSE_LIQUIDITY_SHIFT}


def test_adverse_side_symmetric() -> None:
    # SHORT with mirrored reads: OI unwind + price UP (adverse for short) + buying run + high taker z.
    long_facts = _adverse(
        _frame(side=Side.LONG),
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
        taker_ratio_run_signed=-4,
        taker_ratio_z=-2.0,
    )
    short_facts = _adverse(
        _frame(side=Side.SHORT),
        oi_delta_z=-3.0,
        price_change_frac=+0.01,
        taker_ratio_run_signed=+4,
        taker_ratio_z=+2.0,
    )
    assert _situations(long_facts) == _situations(short_facts) == {
        Situation.ADVERSE_LIQUIDITY_SHIFT
    }


def test_adverse_taker_run_below_min_abstains() -> None:
    # Adverse run of 2 (< min 3) -> taker factor does not fire; only OI -> 1 < 2 -> abstain.
    facts = _adverse(
        _frame(),
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
        taker_ratio_run_signed=-2,
        taker_ratio_z=-2.0,
    )
    assert facts == ()


def test_adverse_maps_to_p2_partial_exit_policy() -> None:
    entry = _POLICY[Situation.ADVERSE_LIQUIDITY_SHIFT]
    assert entry.priority is Priority.P2_FORCED_REDUCE


# ----------------------------------------------------------------- REVERSAL


def _reversal(frame, *, htf_candles, momentum_value, **reads):
    return classify_reversal_situation(
        frame,
        htf_candles=htf_candles,
        momentum_value=momentum_value,
        flow_reads=FlowReads(**reads),
        reversal_config=_REVERSAL,
        flow_config=_ADVERSE,
    )


def test_reversal_fires_on_all_three_categories_long() -> None:
    # (1) bearish HTF pattern + volume expansion, (2) momentum collapse, (3) >= 1 flow factor.
    facts = _reversal(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
    )
    assert _situations(facts) == {Situation.REVERSAL_EVIDENCE}


def test_reversal_abstains_on_two_categories_no_flow() -> None:
    # Pattern + momentum but NO flow factor -> 2 categories -> no REVERSAL (and not downgraded here).
    facts = _reversal(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
    )
    assert facts == ()


def test_reversal_abstains_without_momentum_collapse() -> None:
    # Pattern + flow but momentum only mildly negative (-0.3 > -0.5) -> category (2) abstains.
    facts = _reversal(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.3,
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
    )
    assert facts == ()


def test_reversal_abstains_without_volume_expansion() -> None:
    # A genuine bearish pattern + momentum + flow, but the trigger bar volume is NOT expanded -> (1) off.
    facts = _reversal(
        _frame(),
        htf_candles=_bearish_reversal_htf(last_volume=100.0),  # equal to filler -> no expansion
        momentum_value=-0.7,
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
    )
    assert facts == ()


def test_reversal_never_fires_on_a_single_candle() -> None:
    # A single (or two) bar HTF series cannot satisfy the >= 3-bar pattern -> category (1) abstains.
    one_bar = [_bar(24, 105.0, 105.2, 98.5, 99.0, 300.0)]
    facts = _reversal(
        _frame(),
        htf_candles=one_bar,
        momentum_value=-0.9,
        oi_delta_z=-4.0,
        price_change_frac=-0.02,
    )
    assert facts == ()


def test_reversal_abstains_when_momentum_missing() -> None:
    facts = _reversal(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=None,
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
    )
    assert facts == ()


def test_reversal_side_symmetric() -> None:
    long_facts = _reversal(
        _frame(side=Side.LONG),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
    )
    short_facts = _reversal(
        _frame(side=Side.SHORT),
        htf_candles=_bullish_reversal_htf(),
        momentum_value=-0.7,  # momentum is side-normalized: -0.7 = against thesis for either side
        oi_delta_z=-3.0,
        price_change_frac=+0.01,  # up = adverse for a short
    )
    assert _situations(long_facts) == _situations(short_facts) == {Situation.REVERSAL_EVIDENCE}


def test_reversal_maps_to_p2_exit_only_policy() -> None:
    from auto_trade.manage.models import ManageAction

    entry = _POLICY[Situation.REVERSAL_EVIDENCE]
    assert entry.priority is Priority.P2_FORCED_REDUCE
    assert entry.action is ManageAction.EXIT_ONLY


# ----------------------------------------------------------------- config guards


@pytest.mark.parametrize(
    "kwargs",
    [
        {"oi_unwind_z": 2.5},  # must be negative
        {"taker_flip_z": 0.0},  # must be negative
        {"taker_min_run": 0},  # must be >= 1
        {"funding_crowd_pct": 0.5},  # must be > 0.5
        {"funding_crowd_pct": 1.5},  # must be <= 1.0
        {"adverse_min_factors": 1},  # must be 2 or 3
        {"adverse_min_factors": 4},
    ],
)
def test_adverse_config_rejects_bad_values(kwargs) -> None:
    with pytest.raises(ValueError):
        AdverseFlowConfig(**kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"momentum_collapse": 0.0},  # must be < 0
        {"momentum_collapse": -1.5},  # must be >= -1
        {"vol_expansion_mult": 1.0},  # must be > 1
        {"vol_lookback": 0},
        {"vol_min_bars": 30},  # must not exceed vol_lookback (default 20)
    ],
)
def test_reversal_config_rejects_bad_values(kwargs) -> None:
    with pytest.raises(ValueError):
        ReversalConfig(**kwargs)


# ------------------------------------------- DC-2 record-only per-bar flow companion
#
# The bar-level taker aggregates the SAME kline response already carries (DC-1) are attached to a
# FIRED fact as a record-only companion ref. The load-bearing property is that they are OBSERVATION,
# never judgment: no threshold is invented from an unmeasured distribution, so the companion must not
# be able to change WHETHER either detector fires (mutation-locked below).


def _with_flow(bars, *, buy_share: float):
    """The same HTF bars, carrying the DC-1 taker aggregate at a fixed taker-buy share of volume."""
    return [replace(bar, taker_buy_volume=bar.volume * buy_share) for bar in bars]


def test_reversal_carries_the_record_only_bar_flow_companion() -> None:
    bars = _with_flow(_bearish_reversal_htf(), buy_share=0.3)
    facts = _reversal(
        _frame(),
        htf_candles=bars,
        momentum_value=-0.7,
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
    )

    (fact,) = facts
    companions = [ref for ref in fact.evidence_refs if ref.startswith("bar_flow:")]
    assert companions == list(bar_flow_evidence(bars))
    # The companion quotes the observe organ verbatim (one derivation, no manage-local dialect).
    observed = build_bar_flow_facts(bars)
    assert observed.delta_ratio is not None
    assert f"ratio={observed.delta_ratio:.6g}" in companions[0]
    assert "cvd_slope=" in companions[0]


def test_bar_flow_companion_is_absent_on_a_window_without_taker_aggregates() -> None:
    # Pre-DC-1 bars (the existing fixtures): no aggregate -> no companion ref, never a fabricated 0.
    facts = _reversal(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
    )

    (fact,) = facts
    assert not [ref for ref in fact.evidence_refs if ref.startswith("bar_flow:")]
    assert bar_flow_evidence(_bearish_reversal_htf()) == ()


@pytest.mark.parametrize("buy_share", (0.0, 0.3, 0.5, 0.7, 1.0, None))
def test_bar_flow_companion_never_moves_the_firing_decision(buy_share) -> None:
    """Mutation lock: sweeping the flow block from fully-sold to fully-bought (and absent) leaves the
    fired situation set AND every judgment evidence ref byte-identical — only the companion differs."""
    plain_bars = _bearish_reversal_htf()
    mutated = (
        plain_bars if buy_share is None else _with_flow(plain_bars, buy_share=buy_share)
    )

    def _judgment_refs(facts):
        return tuple(
            tuple(ref for ref in fact.evidence_refs if not ref.startswith("bar_flow:"))
            for fact in facts
        )

    fired_baseline = _reversal(
        _frame(), htf_candles=plain_bars, momentum_value=-0.7,
        oi_delta_z=-3.0, price_change_frac=-0.01,
    )
    fired_mutated = _reversal(
        _frame(), htf_candles=mutated, momentum_value=-0.7,
        oi_delta_z=-3.0, price_change_frac=-0.01,
    )
    assert _situations(fired_mutated) == _situations(fired_baseline) == {
        Situation.REVERSAL_EVIDENCE
    }
    assert _judgment_refs(fired_mutated) == _judgment_refs(fired_baseline)

    # ... and an abstaining tick (no flow factor) stays abstaining under the same sweep.
    assert _reversal(_frame(), htf_candles=mutated, momentum_value=-0.7) == ()
    # ADVERSE is flow-read-only and never reads the candle window at all.
    assert _adverse(_frame(), oi_delta_z=-3.0, price_change_frac=-0.01) == ()
