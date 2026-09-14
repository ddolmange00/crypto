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

from auto_trade.position.flow_facts import (
    AdverseFlowConfig,
    FactorEvaluationState,
    FlowReads,
    ReversalConfig,
    bar_flow_evidence,
    classify_adverse_situation,
    classify_reversal_situation,
    evaluate_flow_factors,
    evaluate_reversal_categories,
    validate_flow_factor_evaluations,
)
from auto_trade.market_data.indicators import build_bar_flow_facts
from auto_trade.position.models import Priority, Situation
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import _POLICY
from auto_trade.market_data.models import CandleBar, Timeframe
from auto_trade.strategies.models import Side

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


def _bearish_reversal_htf(
    *, last_volume: float = 300.0, filler_volume: float = 100.0, filler_bars: int = 23
):
    """HTF bars: flat filler + a bull bar + a bearish-engulfing trigger on expanded volume.

    ``directional_reversal_pattern(.., Side.SHORT)`` fires on the engulfing (bearish reversal against a
    LONG); the last bar's volume >> the prior mean satisfies the expansion gate. ``filler_bars`` 는
    창 길이를 늘리는 손잡이다(정책 지평을 재는 테스트가 창을 키우기 위해 쓴다).
    """
    bars = [_bar(i, 100.0, 100.5, 99.5, 100.0, filler_volume) for i in range(filler_bars)]
    bars.append(
        _bar(filler_bars, 100.0, 104.5, 99.8, 104.0, filler_volume)
    )  # bull body 100->104
    bars.append(
        _bar(filler_bars + 1, 105.0, 105.2, 98.5, 99.0, last_volume)
    )  # bear engulfs: open>=104, close<=100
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


def test_flow_factor_evaluations_preserve_fired_not_fired_and_unevaluable() -> None:
    evaluations = {
        item.factor_id: item
        for item in evaluate_flow_factors(
            _frame(),
            FlowReads(
                oi_delta_z=-3.0,
                price_change_frac=-0.01,
                taker_ratio_run_signed=-2,
                taker_ratio_z=-2.0,
            ),
            _ADVERSE,
        )
    }
    assert evaluations["oi_unwind"].state is FactorEvaluationState.FIRED
    assert evaluations["taker_flip"].state is FactorEvaluationState.NOT_FIRED
    assert evaluations["funding_crowding"].state is FactorEvaluationState.UNEVALUABLE
    assert "funding_pct_rank" in evaluations["funding_crowding"].reason


def test_classifier_can_reuse_one_flow_factor_evaluation_without_recomputing() -> None:
    reads = FlowReads(
        oi_delta_z=-3.0,
        price_change_frac=-0.01,
        taker_ratio_run_signed=-4,
        taker_ratio_z=-2.0,
    )
    evaluations = evaluate_flow_factors(_frame(), reads, _ADVERSE)
    facts = classify_adverse_situation(
        _frame(),
        flow_reads=reads,
        config=_ADVERSE,
        factor_evaluations=evaluations,
    )
    assert _situations(facts) == {Situation.ADVERSE_LIQUIDITY_SHIFT}


def test_one_fired_factor_with_multiple_refs_does_not_fake_two_factor_gate() -> None:
    reads = FlowReads(oi_delta_z=-3.0, price_change_frac=-0.01)
    evaluations = list(evaluate_flow_factors(_frame(), reads, _ADVERSE))
    evaluations[0] = replace(
        evaluations[0], evidence_refs=(*evaluations[0].evidence_refs, "extra-annotation")
    )
    assert classify_adverse_situation(
        _frame(),
        flow_reads=reads,
        config=_ADVERSE,
        factor_evaluations=tuple(evaluations),
    ) == ()


def test_injected_factor_evaluations_require_exact_ids_and_matching_inputs() -> None:
    reads = FlowReads(oi_delta_z=-3.0, price_change_frac=-0.01)
    evaluations = evaluate_flow_factors(_frame(), reads, _ADVERSE)
    duplicated = (evaluations[0], evaluations[0], evaluations[2])
    with pytest.raises(ValueError, match="canonical factor"):
        classify_adverse_situation(
            _frame(),
            flow_reads=reads,
            config=_ADVERSE,
            factor_evaluations=duplicated,
        )
    with pytest.raises(ValueError, match="do not match"):
        classify_adverse_situation(
            _frame(),
            flow_reads=replace(reads, price_change_frac=-0.02),
            config=_ADVERSE,
            factor_evaluations=evaluations,
        )


def test_durable_factor_validation_rejects_wrong_state_with_right_input_digest() -> None:
    reads = FlowReads(oi_delta_z=-3.0, price_change_frac=-0.01)
    evaluations = list(evaluate_flow_factors(_frame(), reads, _ADVERSE))
    evaluations[0] = replace(
        evaluations[0],
        state=FactorEvaluationState.NOT_FIRED,
        evidence_refs=(),
        reason="threshold_not_met",
    )
    with pytest.raises(ValueError, match="canonical recomputation"):
        validate_flow_factor_evaluations(_frame(), reads, _ADVERSE, evaluations)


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


def test_reversal_quorum_keeps_missing_flow_and_opposite_as_unevaluable() -> None:
    categories = evaluate_reversal_categories(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        flow_reads=FlowReads(),
        reversal_config=_REVERSAL,
        flow_config=_ADVERSE,
        opposite_flow_excess=None,
    )
    states = {item.category_id: item.state for item in categories}
    assert states["htf_pattern"] is FactorEvaluationState.FIRED
    assert states["momentum"] is FactorEvaluationState.FIRED
    assert states["flow"] is FactorEvaluationState.UNEVALUABLE
    assert states["opposite_flow"] is FactorEvaluationState.UNEVALUABLE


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
    from auto_trade.position.models import ManageAction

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
    # 창을 정책 CVD 지평(H1 = 50봉) 위로 늘린다 — 25봉이던 구 픽스처는 지평이 ATR 기간(14)에
    # 묶여 있을 때만 CVD 를 냈다. 창을 지평에 맞추지, 지평을 창에 맞추지 않는다.
    bars = _with_flow(_bearish_reversal_htf(filler_bars=48), buy_share=0.3)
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
    observed = build_bar_flow_facts(bars, tf=Timeframe.M3)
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


# ==================== S8 — SignalFlow 소비 (excess 4번째 축) ====================


def test_s8_flow_excess_is_parameter_free_and_missing_safe():
    from auto_trade.position.signal_flow import SignalFlowCensus, flow_excess
    from datetime import datetime, timezone

    as_of = datetime(2026, 7, 27, tzinfo=timezone.utc)
    census = SignalFlowCensus(
        as_of=as_of, window_seconds=600.0,
        same_count=5, same_weapons=3, opposite_count=4, opposite_weapons=1,
    )
    # measured expectation 2.0: same 5>2 with 3 weapons -> True; opposite 4>2 but ONE weapon
    # (§5.5-1 alpha=1.0 — a single weapon re-emitting = one effective arrival) -> False.
    ex = flow_excess(census, expected_same=2.0, expected_opposite=2.0)
    assert ex.same_excess is True and ex.opposite_excess is False
    # at/below expectation -> False (strict excess).
    ex2 = flow_excess(census, expected_same=5.0, expected_opposite=5.0)
    assert ex2.same_excess is False
    # unmeasurable -> None everywhere (결측=발화 없음).
    none1 = flow_excess(None, expected_same=2.0, expected_opposite=2.0)
    none2 = flow_excess(census, expected_same=2.0, expected_opposite=None)
    assert none1.same_excess is None and none2.opposite_excess is None


def test_s8_reversal_fires_on_three_of_four_and_never_on_two():
    # ≥3 카테고리 요구 불변 lock (설계 S8 검증열). ① (1)패턴+(2)모멘텀+4번째(opposite excess)로
    # 3-of-4 발화 — flow factor 없이도 점화(라이브 0회의 점화원). ② 2-of-4(패턴+excess만)는 여전히
    # 미발화. ③ 4번째 None(pre-S8 호출자) = all-3 필요 그대로(byte-identical).
    ignited = classify_reversal_situation(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        flow_reads=FlowReads(),  # no flow factor
        reversal_config=_REVERSAL,
        flow_config=_ADVERSE,
        opposite_flow_excess=True,
    )
    assert _situations(ignited) == {Situation.REVERSAL_EVIDENCE}
    assert any("opposite_flow:excess" in ref for ref in ignited[0].evidence_refs)
    two_of_four = classify_reversal_situation(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.3,  # (2) abstains
        flow_reads=FlowReads(),
        reversal_config=_REVERSAL,
        flow_config=_ADVERSE,
        opposite_flow_excess=True,
    )
    assert two_of_four == ()
    pre_s8 = classify_reversal_situation(
        _frame(),
        htf_candles=_bearish_reversal_htf(),
        momentum_value=-0.7,
        flow_reads=FlowReads(),
        reversal_config=_REVERSAL,
        flow_config=_ADVERSE,
    )
    assert pre_s8 == ()  # 4th unconfirmed -> the original all-3 bar unchanged


def test_s8_adverse_counts_opposite_excess_as_one_additive_factor():
    # min 2 불변: 시장-flow 인자 1개 + excess = 2 -> 발화; excess 단독(1) = 미발화;
    # None/False = pre-S8 byte-identical.
    one_factor = dict(oi_delta_z=-3.0, price_change_frac=-0.01)
    fired = classify_adverse_situation(
        _frame(),
        flow_reads=FlowReads(**one_factor),
        config=_ADVERSE,
        opposite_flow_excess=True,
    )
    assert _situations(fired) == {Situation.ADVERSE_LIQUIDITY_SHIFT}
    alone = classify_adverse_situation(
        _frame(), flow_reads=FlowReads(), config=_ADVERSE, opposite_flow_excess=True
    )
    assert alone == ()
    baseline = classify_adverse_situation(
        _frame(), flow_reads=FlowReads(**one_factor), config=_ADVERSE
    )
    assert baseline == ()  # one factor < min 2, unchanged without the excess


# ── S8 — the hold grant rides the single gate; alignment is present-only ──────────────────────────


def test_s8_hold_grant_never_bypasses_the_floor_or_the_none_denominator_ban():
    # 3채널 검수 S1 봉합 lock: the direct ``time_axis_hold_permitted = True`` form held a losing or
    # UNEVALUABLE runner past its time stop — the exact "unbounded-negative defect the contract
    # bans". The grant must ride ``_time_axis_hold_permitted`` with a bounded floor.
    from auto_trade.position.service import (
        ManageHoldContext,
        _flow_extended_hold_context,
        _time_axis_hold_permitted,
    )
    from auto_trade.position.signal_flow import SignalFlowExcess

    fired = SignalFlowExcess(same_excess=True, opposite_excess=False)

    def permitted(favorable_r, ctx=None):
        return _time_axis_hold_permitted(
            favorable_r, _flow_extended_hold_context(ctx, fired)
        )

    # The two bans hold for the flow axis exactly as for every other axis.
    assert permitted(None) is False          # missing denominator NEVER holds
    assert permitted(-0.5) is False          # losing beyond the (breakeven) floor NEVER holds
    assert permitted(0.0) is True            # at the floor: the axis's only widening today
    assert permitted(0.3) is True            # winner held (pure profit gate, unchanged)
    # A deeper BOUNDED floor from an existing context is honored, not deepened.
    ctx = ManageHoldContext(favor_extends_hold=False, hold_floor_r=-0.2)
    assert permitted(-0.1, ctx) is True      # flow activates the context's own bounded floor
    assert permitted(-0.3, ctx) is False     # below that floor still flattens
    # An already-extending context is untouched (deepest floor wins upstream, no double grant).
    extending = ManageHoldContext(favor_extends_hold=True, hold_floor_r=-0.2)
    assert _flow_extended_hold_context(extending, fired) is extending
    # No excess (or unmeasured) -> the context passes through unchanged.
    assert _flow_extended_hold_context(None, None) is None
    silent = SignalFlowExcess(same_excess=None, opposite_excess=None)
    assert _flow_extended_hold_context(None, silent) is None


def test_s8_flow_alignment_is_present_only():
    # 검수 S2 봉합 lock: a half-measured pair must NOT enter the weighted mean — coercing None to
    # "no flow on that side" turns missingness into a directional add signal (결측=판정 없음).
    from auto_trade.position.service import _flow_alignment
    from auto_trade.position.signal_flow import SignalFlowExcess

    def ex(same, opposite):
        return SignalFlowExcess(same_excess=same, opposite_excess=opposite)

    assert _flow_alignment(None) is None
    assert _flow_alignment(ex(None, None)) is None
    assert _flow_alignment(ex(True, None)) is None      # the defect case: was +1.0
    assert _flow_alignment(ex(None, True)) is None
    assert _flow_alignment(ex(True, False)) == 1.0
    assert _flow_alignment(ex(False, True)) == -1.0
    assert _flow_alignment(ex(True, True)) == 0.0
    assert _flow_alignment(ex(False, False)) == 0.0
