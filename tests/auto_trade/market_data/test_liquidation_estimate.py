"""U5 — the assumption-conditional liquidation ESTIMATE, its refusals and its evaluation gate.

Every test here locks a claim the surface makes about itself. The ones that matter most are not
the arithmetic: they are the REFUSALS (no bracket table -> no numbers), the SIGN (long
liquidations sit below the mark), the CONSUMPTION CAP (price touching a bin never removes it
whole) and the POINT-IN-TIME gate (a prediction is never scored before its horizon closes, and
never against a print outside it).
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.liquidation_estimate import (
    ALT_LEVERAGE_PRIOR,
    CELL_STATUS_CONSUMED,
    DEFAULT_LIQUIDATION_ESTIMATE_POLICY,
    ESTIMATE_STATUS_ESTIMATED,
    ESTIMATE_STATUS_REFUSED,
    FORCE_ORDER_DENOMINATOR_BASIS,
    LIQUIDATION_ESTIMATE_EVIDENCE_KIND,
    MAJOR_LEVERAGE_PRIOR,
    SIDE_LONG_LIQ,
    SIDE_SHORT_LIQ,
    LeverageBucket,
    LeveragePrior,
    LIQUIDATION_ESTIMATE_POLICY_VERSION,
    LiquidationCell,
    LiquidationEstimate,
    MaintenanceBracketTable,
    MaintenanceBracketTier,
    apply_decay_and_consumption,
    decay_factor,
    estimate_definition_payload,
    estimate_liquidation_distribution,
    evaluate_liquidation_estimate,
    leverage_prior_for,
    policy_for,
    projected_liquidation_price_bracketed,
)
from auto_trade.market_data.models import (
    CandleBar,
    LiquidationPrint,
    SourceAvailability,
    SourceMetricIdentity,
    eligible_for_decision,
)

NOW = datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc)
MARK = 100_000.0


def flat_table(symbol: str = "BTCUSDT", rate: float = 0.004) -> MaintenanceBracketTable:
    return MaintenanceBracketTable(
        symbol=symbol, version="test-bracket-v1", source="unit-test",
        effective_date="2026-09-13",
        tiers=(MaintenanceBracketTier(max_notional=1_000_000.0,
                                      maintenance_margin_rate=rate, maintenance_amount=0.0),),
    )


def bar(index: int, *, buy_quote: float, close: float) -> CandleBar:
    open_time = NOW - timedelta(minutes=(20 - index) * 5)
    return CandleBar(
        open_time=open_time, close_time=open_time + timedelta(minutes=5),
        open=MARK, high=max(MARK, close) * 1.0005, low=min(MARK, close) * 0.9995, close=close,
        volume=10.0, quote_volume=1_000_000.0,
        taker_buy_volume=buy_quote / MARK, taker_buy_quote_volume=buy_quote,
    )


def rising_oi_with_buy_pressure():
    """OI flat while the tape is balanced, then rising while the tape turns strongly buy-side.

    This is R1 §1.2's first prior row ("가격 상승 + CVD 상승 + OI 상승 -> 신규 롱 우세") expressed
    as inputs: only the buy-dominant bars carry OI growth, so the attributable notional is the
    notional the flow prior tilts LONG.
    """
    samples, candles = [], []
    for index in range(21):
        moment = NOW - timedelta(minutes=(20 - index) * 5)
        open_interest = 1000.0 if index < 15 else 1000.0 + (index - 14) * 20.0
        samples.append((moment.timestamp(), open_interest, MARK))
    for index in range(20):
        buy_quote = 500_000.0 if index < 15 else 920_000.0
        close = MARK * (1.004 if index >= 15 else 1.0)
        candles.append(bar(index, buy_quote=buy_quote, close=close))
    return samples, candles


def estimate(**overrides):
    samples, candles = rising_oi_with_buy_pressure()
    kwargs = dict(
        symbol="BTCUSDT", decision_at=NOW, mark=MARK, oi_mark_samples=samples,
        candles=candles, atr_1h=400.0, bracket_table=flat_table(),
    )
    kwargs.update(overrides)
    return estimate_liquidation_distribution(**kwargs)


# -- (a) sign: a long liquidation sits BELOW the mark ------------------------


def test_rising_open_interest_under_buy_pressure_puts_long_liquidations_below_mark():
    result = estimate()
    assert result.status == ESTIMATE_STATUS_ESTIMATED
    longs = [cell for cell in result.cells if cell.side == SIDE_LONG_LIQ]
    shorts = [cell for cell in result.cells if cell.side == SIDE_SHORT_LIQ]
    assert longs and shorts
    # The whole reason the side label exists: a LONG is forced out beneath its entry.
    assert max(cell.price_bin_high for cell in longs) <= MARK
    assert min(cell.price_bin_low for cell in shorts) >= MARK
    long_notional = math.fsum(cell.expected_notional for cell in longs)
    short_notional = math.fsum(cell.expected_notional for cell in shorts)
    assert long_notional > short_notional


def _fixed_mark_bars(count: int, price: float):
    """Balanced, flat bars — the direction prior stays at 0.5 so only the QUANTITY axis moves."""
    out = []
    for index in range(count):
        open_time = NOW - timedelta(minutes=(count - index) * 5)
        out.append(
            CandleBar(
                open_time=open_time, close_time=open_time + timedelta(minutes=5),
                open=price, high=price * 1.001, low=price * 0.999, close=price,
                volume=1_000_000.0 / price, quote_volume=1_000_000.0,
                taker_buy_volume=500_000.0 / price, taker_buy_quote_volume=500_000.0,
            )
        )
    return out


def _trajectory(steps, *, prints=()):
    """``steps`` is ``[(open_interest, mark), ...]`` ending AT the decision instant."""
    samples = [
        ((NOW - timedelta(minutes=(len(steps) - 1 - index) * 5)).timestamp(), oi, mark)
        for index, (oi, mark) in enumerate(steps)
    ]
    return estimate_liquidation_distribution(
        symbol="BTCUSDT", decision_at=NOW, mark=steps[-1][1], oi_mark_samples=samples,
        candles=_fixed_mark_bars(len(steps), steps[0][1]), atr_1h=None,
        bracket_table=flat_table(), liquidation_prints=prints,
    )


# -- (a2) A6 #1: the quantity axis and the revaluation axis are never fused ---


def test_a_price_only_move_creates_no_new_notional_and_is_reported_as_revaluation():
    """A6 #1 counter-example 1: OI 1000 -> 1000 while the mark runs 100 -> 110.

    ``Δ(OI x mark)`` called that 10,000 of brand new leveraged inventory. Not one contract was
    opened; the book was simply repriced, and R1 §1.2 attributes only ``ΔOI``.
    """
    result = _trajectory([(1000.0, 100.0), (1000.0, 110.0)])
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "no_attributable_open_interest_growth"
    assert result.cells == ()
    coverage = result.assumptions["coverage"]
    assert coverage["steps_attributed"] == 0
    assert coverage["revaluation_notional"] == pytest.approx(10_000.0)


def test_falling_open_interest_under_a_rising_mark_still_creates_nothing():
    """A6 #1 counter-example 2: OI 1000 -> 990 on the same 100 -> 110 move minted 8,900.

    Positions CLOSED here. A formula that can mint a liquidation cluster out of a reduction is
    not measuring the thing it is named after.
    """
    result = _trajectory([(1000.0, 100.0), (990.0, 110.0)])
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "open_interest_only_fell_in_window"
    assert result.cells == ()
    coverage = result.assumptions["coverage"]
    assert coverage["steps_attributed"] == 0
    # 10 contracts closed at the step's mark — the honest reduction, not a 8,900 "cluster".
    assert coverage["reduction_notional"] == pytest.approx(1_100.0)
    assert coverage["revaluation_notional"] == pytest.approx(10_000.0)


def test_new_notional_is_the_new_QUANTITY_at_its_own_mark_not_the_notional_delta():
    """The value, not just the sign. OI 1000 -> 1100 while the mark runs 100 -> 110.

    100 contracts opened, and the mark that stood beside them was 110, so 11,000 of hypothetical
    inventory appeared. ``Δ(OI x mark)`` answers 21,000 — it bills the new positions AND the
    repricing of the 1000 that were already there. Both numbers are positive, so only the
    magnitude can tell the two formulas apart.
    """
    result = _trajectory([(1000.0, 100.0), (1100.0, 110.0)])
    assert result.status == ESTIMATE_STATUS_ESTIMATED
    assert result.total_expected_notional == pytest.approx(11_000.0)
    assert result.total_expected_notional != pytest.approx(21_000.0)
    # The other 10,000 is the repricing of the standing book, on its own axis.
    assert result.assumptions["coverage"]["revaluation_notional"] == pytest.approx(10_000.0)


def test_a_sub_threshold_quantity_step_under_a_large_price_move_stays_noise():
    """The noise gate belongs on the quantity axis too, not only the attribution.

    0.1 of 1000 contracts is 0.01% — an order of magnitude under the 0.02% floor, i.e. noise.
    Measured on ``Δ(OI x mark)`` the same step is a 21% jump, sails through the gate and mints a
    cluster out of what is, in contracts, nothing.
    """
    result = _trajectory([(1000.0, 100.0), (1000.1, 110.0)])
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "no_attributable_open_interest_growth"
    assert result.assumptions["coverage"]["steps_attributed"] == 0
    assert result.assumptions["coverage"]["revaluation_notional"] == pytest.approx(10_000.0)


def test_the_quantity_axis_still_attributes_a_real_open_interest_increase():
    """The other half of the guard: separating the axes must not make the surface blind."""
    result = _trajectory([(1000.0, 100.0), (1100.0, 100.0)])
    assert result.status == ESTIMATE_STATUS_ESTIMATED
    # 100 new contracts at a mark of 100, undecayed (the step lands on the decision instant).
    assert result.total_expected_notional == pytest.approx(10_000.0)
    assert result.assumptions["coverage"]["revaluation_notional"] == 0.0


# -- (a3) A6 #2: a reduction consumes standing inventory ----------------------


def test_two_open_interest_trajectories_leave_different_inventory():
    """A6 #2: 1000->1100->1000 and 1000->1100->1100 both left 9985.569855219026.

    The reduction was recorded and then dropped, so the surface could not tell a book that gave
    its new inventory straight back from one that kept it. R1 §1.2's "consume existing inventory"
    is the missing half.
    """
    gave_back = _trajectory([(1000.0, 100.0), (1100.0, 100.0), (1000.0, 100.0)])
    kept = _trajectory([(1000.0, 100.0), (1100.0, 100.0), (1100.0, 100.0)])
    assert gave_back.status == kept.status == ESTIMATE_STATUS_ESTIMATED
    assert gave_back.total_remaining_notional < kept.total_remaining_notional
    # 100 of 1100 contracts closed -> the attributed inventory loses exactly that share.
    assert gave_back.total_remaining_notional == pytest.approx(
        kept.total_remaining_notional * (1.0 - 100.0 / 1100.0)
    )
    assert gave_back.assumptions["coverage"]["steps_reduced"] == 1
    assert kept.assumptions["coverage"]["steps_reduced"] == 0


def test_a_realized_print_empties_the_cluster_it_landed_in():
    """A6 #2, second half: the realized-print term runs on the production path.

    A print inside a cell's bin spends against THAT cell; one far from every bin spends nothing,
    so a quiet tape and an emptied wall never look the same on the screen. The print here lands
    AFTER the inflow it spends against — the other order is its own test below (A6b #2).
    """
    trajectory = [(1000.0, 100.0), (1100.0, 100.0), (1100.0, 100.0)]
    baseline = _trajectory(trajectory)
    assert baseline.cells
    target = max(baseline.cells, key=lambda item: item.expected_notional)
    hit = _trajectory(
        trajectory,
        prints=(
            LiquidationPrint(
                symbol="BTCUSDT", event_time_ms=int((NOW - timedelta(minutes=1)).timestamp() * 1000),
                received_at=NOW, side="SELL" if target.side == SIDE_LONG_LIQ else "BUY",
                price=target.price_bin_mid, quantity=1.0, payload_digest="realized-1",
            ),
        ),
    )
    consumed = {item.price_bin_mid: item.consumed_notional for item in hit.cells}
    assert consumed[target.price_bin_mid] > 0.0
    assert hit.total_remaining_notional < baseline.total_remaining_notional
    assert hit.assumptions["coverage"]["liquidation_prints_in_window"] == 1
    assert hit.assumptions["coverage"]["consumed_notional"] > 0.0
    # The heatmap draws what is LEFT, so consumption is visible to the reader, not just stored.
    assert math.fsum(
        value for value in hit.heatmap_value()["amounts"][0] if value is not None
    ) == pytest.approx(hit.total_remaining_notional)


def test_a_print_before_the_attribution_window_is_not_spent_on_this_surface():
    """Point-in-time on the print clock too: an old print already spent itself on an old tick."""
    window = DEFAULT_LIQUIDATION_ESTIMATE_POLICY.attribution_window_seconds
    baseline = _trajectory([(1000.0, 100.0), (1100.0, 100.0), (1100.0, 100.0)])
    target = max(baseline.cells, key=lambda item: item.expected_notional)
    stale = _trajectory(
        [(1000.0, 100.0), (1100.0, 100.0), (1100.0, 100.0)],
        prints=(
            LiquidationPrint(
                symbol="BTCUSDT",
                event_time_ms=int((NOW - timedelta(seconds=window + 60)).timestamp() * 1000),
                received_at=NOW, side="SELL" if target.side == SIDE_LONG_LIQ else "BUY",
                price=target.price_bin_mid, quantity=1.0, payload_digest="stale-1",
            ),
        ),
    )
    assert stale.assumptions["coverage"]["liquidation_prints_in_window"] == 0
    assert stale.total_remaining_notional == pytest.approx(baseline.total_remaining_notional)


def test_falling_open_interest_produces_a_reduction_not_a_cluster():
    """R1 §1.2: a drop in OI is position REDUCTION; it may never manufacture a new cell."""
    samples = [
        ((NOW - timedelta(minutes=(20 - index) * 5)).timestamp(), 1000.0 - index * 10.0, MARK)
        for index in range(21)
    ]
    _, candles = rising_oi_with_buy_pressure()
    result = estimate(oi_mark_samples=samples, candles=candles)
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "open_interest_only_fell_in_window"
    assert result.cells == ()
    assert result.assumptions["coverage"]["reduction_notional"] > 0


# -- (a4) A6b #2: consumption obeys the clock --------------------------------


def _print_at(moment, price, *, side=SIDE_LONG_LIQ, notional=None, digest="p"):
    """One realized print stamped at ``moment``; ``notional`` is price x quantity."""
    quantity = 1.0 if notional is None else float(notional) / float(price)
    return LiquidationPrint(
        symbol="BTCUSDT", event_time_ms=int(moment.timestamp() * 1000), received_at=NOW,
        side="SELL" if side == SIDE_LONG_LIQ else "BUY",
        price=price, quantity=quantity, payload_digest=digest,
    )


def test_a_print_cannot_consume_inventory_that_did_not_exist_yet():
    """A6b #2, astra's repro: price 100, OI 11:50=1000 -> 11:55=1000 -> 12:00=1100.

    Every inflow used to be summed BEFORE any print was spent, so the print's own clock was
    thrown away and an 11:54 print emptied a cluster attributed at 12:00 — it liquidated
    positions that had not been opened yet, and the surface fell 10,000 -> 9,333.33 on it.
    """
    trajectory = [(1000.0, 100.0), (1000.0, 100.0), (1100.0, 100.0)]
    baseline = _trajectory(trajectory)
    assert baseline.total_expected_notional == pytest.approx(10_000.0)
    target = max(baseline.cells, key=lambda item: item.expected_notional)

    # 11:54 — one minute BEFORE the 11:55 sample and six before the 12:00 inflow.
    early = _trajectory(
        trajectory,
        prints=(_print_at(NOW - timedelta(minutes=6), target.price_bin_mid,
                          side=target.side, digest="early"),),
    )
    assert early.total_remaining_notional == pytest.approx(10_000.0)
    assert early.assumptions["coverage"]["consumed_notional"] == 0.0
    assert early.assumptions["coverage"]["liquidation_prints_in_window"] == 1
    assert early.assumptions["coverage"]["liquidation_prints_spent"] == 0

    # The same print at the instant the inventory appears DOES consume: inventory attributed at
    # a timestamp did stand at that timestamp, so a tie is consumable.
    same = _trajectory(
        trajectory,
        prints=(_print_at(NOW, target.price_bin_mid, side=target.side, digest="same"),),
    )
    assert same.total_remaining_notional < 10_000.0
    assert same.assumptions["coverage"]["liquidation_prints_spent"] == 1


def test_consumption_is_ordered_against_the_inflow_that_preceded_it():
    """Two prints, identical except for their clock: only the later one finds inventory."""
    trajectory = [(1000.0, 100.0), (1100.0, 100.0), (1100.0, 100.0)]
    target = max(_trajectory(trajectory).cells, key=lambda item: item.expected_notional)
    before = _trajectory(
        trajectory,
        prints=(_print_at(NOW - timedelta(minutes=8), target.price_bin_mid,
                          side=target.side, digest="before"),),
    )
    after = _trajectory(
        trajectory,
        prints=(_print_at(NOW - timedelta(minutes=2), target.price_bin_mid,
                          side=target.side, digest="after"),),
    )
    assert before.assumptions["coverage"]["liquidation_prints_spent"] == 0
    assert after.assumptions["coverage"]["liquidation_prints_spent"] == 1
    assert before.total_remaining_notional > after.total_remaining_notional


def test_a_reduction_after_a_consumption_scales_the_consumed_share_with_the_claim():
    """An OI reduction shrinks the whole attributed claim, consumed part included.

    Two identical windows — same sample instants, same inflow, same print — differing only in
    whether the last step gives 50 of the 1100 contracts back. Scaling only the gross side would
    leave ``remaining`` short by the consumed slice and make a reduction look bigger than it was;
    scaling both keeps ``remaining`` shrinking by exactly ``survival`` and the cell invariant
    (``consumed <= expected``) true without relying on the constructor's cap to hide it.
    """
    kept = [(1000.0, 100.0), (1100.0, 100.0), (1100.0, 100.0)]
    given_back = [(1000.0, 100.0), (1100.0, 100.0), (1050.0, 100.0)]
    target = max(_trajectory(kept).cells, key=lambda item: item.expected_notional)
    spend = (_print_at(NOW - timedelta(minutes=4), target.price_bin_mid,
                       side=target.side, notional=200.0, digest="mid"),)
    before = _trajectory(kept, prints=spend)
    after = _trajectory(given_back, prints=spend)

    survival = 1.0 - 50.0 / 1100.0
    assert before.assumptions["coverage"]["steps_reduced"] == 0
    assert after.assumptions["coverage"]["steps_reduced"] == 1
    assert before.assumptions["coverage"]["liquidation_prints_spent"] == 1
    assert after.assumptions["coverage"]["liquidation_prints_spent"] == 1
    consumed_before = before.assumptions["coverage"]["consumed_notional"]
    consumed_after = after.assumptions["coverage"]["consumed_notional"]
    assert consumed_before > 0.0
    assert consumed_after == pytest.approx(consumed_before * survival)
    assert after.total_remaining_notional == pytest.approx(
        before.total_remaining_notional * survival
    )
    for cell in after.cells:
        assert cell.consumed_notional <= cell.expected_notional + 1e-9
        assert cell.remaining_notional >= 0.0


# -- (b) leverage prior: weights sum to 1, grid is validated ------------------


@pytest.mark.parametrize("prior", [MAJOR_LEVERAGE_PRIOR, ALT_LEVERAGE_PRIOR])
def test_shipped_leverage_priors_are_proper_distributions(prior):
    assert abs(math.fsum(bucket.weight for bucket in prior.buckets) - 1.0) < 1e-12
    assert abs(math.fsum(weight for _, _, weight in prior.weighted_levels()) - 1.0) < 1e-12
    assert prior.payload()["basis"] == "engineering_prior_unverified"


def test_a_prior_whose_weights_do_not_sum_to_one_is_refused_not_renormalized():
    with pytest.raises(ValueError, match="must sum to 1"):
        LeveragePrior(version="broken", buckets=(
            LeverageBucket("a", (2.0, 5.0), 0.5), LeverageBucket("b", (10.0,), 0.4),
        ))


@pytest.mark.parametrize("levels", [(1.0, 5.0), (5.0, 2.0), (2.0, 2.0), ()])
def test_a_malformed_leverage_grid_is_rejected(levels):
    with pytest.raises(ValueError):
        LeverageBucket("bad", levels, 1.0)


def test_major_and_alt_symbols_take_the_priors_and_bin_floors_research_names():
    assert leverage_prior_for("BTCUSDT") is MAJOR_LEVERAGE_PRIOR
    assert leverage_prior_for("ETHUSDT") is MAJOR_LEVERAGE_PRIOR
    assert leverage_prior_for("SOLUSDT") is ALT_LEVERAGE_PRIOR
    # R1 §1.5: alts get the wider percentage floor (0.10% vs the majors' 0.05%).
    assert policy_for("SOLUSDT").min_bin_fraction > policy_for("BTCUSDT").min_bin_fraction


# -- (c) bracket iteration converges -----------------------------------------


def test_bracket_iteration_settles_on_the_tier_the_solved_notional_belongs_to():
    """R1 §1.4 steps 1-4: solve, re-select the tier at the solved notional, repeat."""
    table = MaintenanceBracketTable(
        symbol="BTCUSDT", version="two-tier", source="unit-test", effective_date="2026-09-13",
        tiers=(
            MaintenanceBracketTier(50_000.0, 0.004, 0.0),
            MaintenanceBracketTier(1_000_000.0, 0.020, 800.0),
        ),
    )
    # 1.0 BTC at 100k sits in tier 2 at entry AND after the solve, so the returned price must be
    # the one tier 2's coefficients produce, not tier 1's.
    price = projected_liquidation_price_bracketed(
        is_long=True, entry_price=MARK, quantity=1.0, leverage=10.0, table=table
    )
    expected = (MARK - MARK / 10.0 - 800.0) / (1.0 - 0.020)
    assert price == pytest.approx(expected)
    assert table.tier_for(1.0 * price).maintenance_margin_rate == 0.020


def test_a_bracketed_liquidation_price_sits_on_the_loss_side_for_both_sides():
    table = flat_table()
    long_price = projected_liquidation_price_bracketed(
        is_long=True, entry_price=MARK, quantity=1.0, leverage=20.0, table=table)
    short_price = projected_liquidation_price_bracketed(
        is_long=False, entry_price=MARK, quantity=1.0, leverage=20.0, table=table)
    assert long_price < MARK < short_price
    # 20x means roughly a 5% adverse move; the maintenance rate pulls it slightly nearer.
    assert 0.94 * MARK < long_price < 0.96 * MARK
    assert 1.04 * MARK < short_price < 1.06 * MARK


def test_an_unleveraged_hypothetical_has_no_liquidation_price_rather_than_a_made_up_one():
    assert projected_liquidation_price_bracketed(
        is_long=True, entry_price=MARK, quantity=1.0, leverage=1.0, table=flat_table()
    ) is None


# -- (d) decay + consumption boundaries --------------------------------------


def cell(side: str = SIDE_LONG_LIQ, low: float = 99_000.0, high: float = 99_100.0,
         expected: float = 1_000_000.0) -> LiquidationCell:
    return LiquidationCell(
        venue="binance_usdm", symbol="BTCUSDT", side=side,
        price_bin_low=low, price_bin_high=high, leverage_bucket="mid_10_25x",
        expected_notional=expected, confidence=0.5,
        created_at=NOW, available_at=NOW, asof_decision_time=NOW,
        source_receipt_ids=(), decay_half_life_seconds=28800.0,
    )


def test_decay_halves_the_surface_after_exactly_one_half_life():
    assert decay_factor(0.0, 100.0) == 1.0
    assert decay_factor(100.0, 100.0) == pytest.approx(0.5)
    assert decay_factor(200.0, 100.0) == pytest.approx(0.25)


def test_a_bar_crossing_half_the_bin_consumes_half_of_it_plus_the_observed_notional():
    """R1 §1.6 verbatim, including the part that keeps the cluster alive after a touch."""
    base = cell(expected=1_000_000.0)
    # Price covers 99_000-99_050 = exactly half of the 100-wide bin.
    aged = apply_decay_and_consumption(
        (base,), from_at=NOW, to_at=NOW, price_low=99_000.0, price_high=99_050.0,
        observed_prints=((SIDE_LONG_LIQ, 99_020.0, 100_000.0),),
    )
    assert len(aged) == 1
    assert aged[0].consumed_notional == pytest.approx(600_000.0)
    assert aged[0].remaining_notional == pytest.approx(400_000.0)
    assert aged[0].status != CELL_STATUS_CONSUMED


def test_consumption_can_never_exceed_what_the_cell_ever_held():
    """The mutation target. Dropping the ``min(expected, ...)`` cap makes this test fail.

    R1 §1.6: "단순히 가격이 닿았다고 100% 소진시키면 과대소진됩니다" — and the observed force-order
    notional is a SAMPLE, so it must not be able to drive a cell past empty either.
    """
    base = cell(expected=500_000.0)
    aged = apply_decay_and_consumption(
        (base,), from_at=NOW, to_at=NOW, price_low=98_000.0, price_high=100_000.0,
        observed_prints=((SIDE_LONG_LIQ, 99_050.0, 9_000_000.0),),
    )
    assert aged[0].consumed_notional <= aged[0].expected_notional
    assert aged[0].consumed_notional == pytest.approx(500_000.0)
    assert aged[0].remaining_notional == 0.0
    assert aged[0].status == CELL_STATUS_CONSUMED
    # And the invariant is enforced by the type itself, not only by the reducer.
    with pytest.raises(ValueError, match="cannot exceed expected_notional"):
        LiquidationCell(
            venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
            price_bin_low=1.0, price_bin_high=2.0, leverage_bucket="b",
            expected_notional=10.0, confidence=0.1, created_at=NOW, available_at=NOW,
            asof_decision_time=NOW, source_receipt_ids=(), decay_half_life_seconds=1.0,
            consumed_notional=11.0,
        )


def test_observed_notional_is_split_across_the_cells_of_its_bin_and_never_spent_twice():
    """One print, two leverage buckets sharing a bin: the notional is split, not duplicated.

    The split is by what each cell still HOLDS, so a 400k print against 1M and 3M cells lands
    100k / 300k. Spending it on both in full would consume 800k of a 400k liquidation.
    """
    small = cell(expected=1_000_000.0)
    large = cell(expected=3_000_000.0)
    aged = apply_decay_and_consumption(
        (small, large), from_at=NOW, to_at=NOW,
        observed_prints=((SIDE_LONG_LIQ, 99_050.0, 400_000.0),),
    )
    assert [item.consumed_notional for item in aged] == [
        pytest.approx(100_000.0), pytest.approx(300_000.0)
    ]
    assert math.fsum(item.consumed_notional for item in aged) == pytest.approx(400_000.0)


def test_a_print_outside_every_bin_and_a_print_on_the_other_side_consume_nothing():
    """R1 §1.6 spends a print on the CLUSTER it landed in, never on the side at large."""
    base = cell(expected=1_000_000.0)
    far = apply_decay_and_consumption(
        (base,), from_at=NOW, to_at=NOW,
        observed_prints=((SIDE_LONG_LIQ, 50_000.0, 900_000.0),),
    )
    assert far[0].consumed_notional == 0.0
    wrong_side = apply_decay_and_consumption(
        (base,), from_at=NOW, to_at=NOW,
        observed_prints=((SIDE_SHORT_LIQ, 99_050.0, 900_000.0),),
    )
    assert wrong_side[0].consumed_notional == 0.0


def test_a_cell_the_price_never_reached_only_decays():
    base = cell(expected=1_000_000.0)
    aged = apply_decay_and_consumption(
        (base,), from_at=NOW, to_at=NOW + timedelta(seconds=28800),
        price_low=95_000.0, price_high=95_500.0,
    )
    assert aged[0].expected_notional == pytest.approx(500_000.0)
    assert aged[0].consumed_notional == 0.0


# -- refusals: no assumption is ever defaulted -------------------------------


def test_a_symbol_without_a_maintenance_table_gets_a_reason_and_no_numbers():
    result = estimate(bracket_table=None)
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "maintenance_bracket_table_missing"
    assert result.cells == ()
    assert result.assumptions["maintenance_bracket"] is None


def test_a_table_belonging_to_another_symbol_is_refused_rather_than_borrowed():
    result = estimate(bracket_table=flat_table("ETHUSDT"))
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "maintenance_bracket_table_symbol_mismatch"


def test_a_missing_mark_refuses_instead_of_using_the_last_history_row():
    result = estimate(mark=None)
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "mark_unavailable"


def test_too_little_open_interest_history_refuses():
    result = estimate(oi_mark_samples=[(NOW.timestamp(), 1000.0, MARK)])
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.reason == "insufficient_open_interest_history"


def test_history_beyond_the_attribution_window_is_excluded_from_the_window_count():
    stale = [((NOW - timedelta(days=3)).timestamp() + index * 60, 1000.0 + index, MARK)
             for index in range(10)]
    result = estimate(oi_mark_samples=stale)
    assert result.status == ESTIMATE_STATUS_REFUSED
    assert result.assumptions["coverage"]["oi_samples_in_window"] == 0


def test_open_interest_rows_after_the_decision_instant_are_never_read():
    samples, candles = rising_oi_with_buy_pressure()
    future = samples + [
        ((NOW + timedelta(minutes=minute)).timestamp(), 9_000.0, MARK) for minute in (5, 10, 15)
    ]
    baseline = estimate(oi_mark_samples=samples, candles=candles)
    with_future = estimate(oi_mark_samples=future, candles=candles)
    assert with_future.estimate_digest == baseline.estimate_digest


def test_bars_that_close_after_the_decision_instant_are_never_read():
    samples, candles = rising_oi_with_buy_pressure()
    future_bar = CandleBar(
        open_time=NOW, close_time=NOW + timedelta(minutes=5), open=MARK, high=MARK * 1.05,
        low=MARK * 0.99, close=MARK * 1.04, volume=99.0, quote_volume=9_000_000.0,
        taker_buy_volume=90.0, taker_buy_quote_volume=8_900_000.0,
    )
    baseline = estimate(oi_mark_samples=samples, candles=candles)
    with_future = estimate(oi_mark_samples=samples, candles=list(candles) + [future_bar])
    assert with_future.estimate_digest == baseline.estimate_digest


def test_bars_without_taker_aggregates_are_dropped_not_treated_as_balanced():
    samples, candles = rising_oi_with_buy_pressure()
    stripped = [
        CandleBar(open_time=item.open_time, close_time=item.close_time, open=item.open,
                  high=item.high, low=item.low, close=item.close, volume=item.volume)
        for item in candles
    ]
    result = estimate(oi_mark_samples=samples, candles=stripped)
    assert result.assumptions["coverage"]["direction_bars_used"] == 0
    # Still produced, but every step is flagged uninformed and every cell's confidence is 0 —
    # the surface says out loud that no flow reading stands behind its direction.
    assert result.status == ESTIMATE_STATUS_ESTIMATED
    assert result.assumptions["coverage"]["steps_direction_informed"] == 0
    assert all(item.confidence == 0.0 for item in result.cells)


# -- (g) the assumptions travel WITH the surface ------------------------------


def test_every_assumption_family_is_carried_on_the_estimate():
    result = estimate()
    assumptions = result.assumptions
    assert "ASSUMPTION-CONDITIONAL ESTIMATE" in assumptions["declaration"]
    assert assumptions["leverage_prior"]["version"] == MAJOR_LEVERAGE_PRIOR.version
    assert assumptions["maintenance_bracket"]["source"] == "unit-test"
    assert assumptions["policy"]["decay"]["half_life_seconds"] == 28800.0
    assert assumptions["policy"]["p_long"]["form"].startswith("sigmoid(")
    assert assumptions["policy"]["attribution"]["accrued_funding"] == "ignored"
    assert assumptions["realized_comparison_denominator"] == FORCE_ORDER_DENOMINATOR_BASIS


def test_the_digest_changes_when_an_assumption_changes_even_if_the_inputs_do_not():
    baseline = estimate()
    shifted = estimate(bracket_table=flat_table(rate=0.009))
    assert baseline.status == shifted.status == ESTIMATE_STATUS_ESTIMATED
    assert baseline.estimate_digest != shifted.estimate_digest


def test_the_series_definition_holds_the_policy_and_drops_the_observation_metadata():
    """A6 #7: what makes two surfaces the same SERIES is the policy, not this tick's sample count.

    Hashing the whole assumption payload minted a new identity every scan, because the payload
    also carries the sample counts, the ATR, the bin width and the bracket port's ``as_of``.
    A prior change or a maintenance-rate change must still split the series — that is the half
    this must not break.
    """
    baseline = estimate()
    definition = estimate_definition_payload(baseline.assumptions)
    assert "coverage" not in definition
    assert "effective_date" not in definition["maintenance_bracket"]
    assert definition["leverage_prior"]["version"] == MAJOR_LEVERAGE_PRIOR.version
    assert definition["maintenance_bracket"]["tiers"][0]["maintenance_margin_rate"] == 0.004

    # Same policy, different observation (fewer OI rows, a different ATR, a later bracket stamp).
    samples, candles = rising_oi_with_buy_pressure()
    fewer = estimate(oi_mark_samples=samples[5:], candles=candles, atr_1h=900.0)
    assert fewer.assumptions["coverage"] != baseline.assumptions["coverage"]
    assert estimate_definition_payload(fewer.assumptions) == definition
    later_stamp = MaintenanceBracketTable(
        symbol="BTCUSDT", version="test-bracket-v1", source="unit-test",
        effective_date="2026-09-14",
        tiers=(MaintenanceBracketTier(max_notional=1_000_000.0,
                                      maintenance_margin_rate=0.004, maintenance_amount=0.0),),
    )
    assert estimate_definition_payload(estimate(bracket_table=later_stamp).assumptions) == definition

    # A real policy change still splits it.
    assert estimate_definition_payload(estimate(bracket_table=flat_table(rate=0.009)).assumptions) != definition


def test_the_heatmap_value_matches_the_shape_the_desk_renderer_requires():
    value = estimate().heatmap_value()
    assert value["x_axis"] == [NOW.timestamp()]
    prices = value["y_axis"]
    assert prices and all(prices[i] > prices[i - 1] for i in range(1, len(prices)))
    assert len(value["amounts"]) == 1 and len(value["amounts"][0]) == len(prices)
    assert all(item is None or item > 0 for item in value["amounts"][0])


# -- (f) identity: an estimate is not a vendor model and cannot enter a decision


def estimate_availability(kind: str = LIQUIDATION_ESTIMATE_EVIDENCE_KIND,
                          admissibility: str = "unusable") -> SourceAvailability:
    identity = SourceMetricIdentity(
        provider="auto_trade", metric="liquidation_estimate_v1", asset="BTC", chain=None,
        venue="binance_usdm", population="assumption_conditional_hypothetical_positions:BTCUSDT",
        population_version="engineering_prior_v1_major", period="scan_tick",
        query_definition_digest="d", unit="quote_notional_usdt",
        method_version="liquidation_estimate_v1",
    )
    return SourceAvailability(
        identity=identity, observation_key="k", evidence_kind=kind,
        measurement_start=None, measurement_end=NOW, model_issued_at=NOW,
        forecast_target_start=None, forecast_target_end=None, computed_at=NOW,
        published_at=None, received_at=NOW, available_at=NOW, revision_id="r",
        supersedes_revision_id=None, revision_order=None, receipt_id="receipt",
        raw_digest="raw", status="current", coverage_basis="assumption_conditional_estimate_cells",
        coverage_domain_digest="domain", coverage_numerator=3, coverage_denominator=None,
        exhaustive=False, proxy_definition_digest=None,
        computation_admissibility=admissibility, admissibility_reason="observation_only",
    )


def test_the_estimate_kind_is_its_own_kind_and_never_the_vendor_model_kind():
    fact = estimate_availability()
    assert fact.evidence_kind == "estimate" != "model"
    assert fact.identity.provider == "auto_trade"


def test_an_estimate_can_never_become_a_decision_input_even_if_marked_usable():
    """Observation-only is a property of the KIND, not of a producer-side flag.

    A later slice that wants to promote the surface has to delete the guard deliberately; it
    cannot happen by a caller flipping ``computation_admissibility``.
    """
    assert eligible_for_decision(estimate_availability(), NOW) is False
    assert eligible_for_decision(estimate_availability(admissibility="usable"), NOW) is False


# -- (e) evaluation is point-in-time -----------------------------------------


def liquidation_print(minutes: float, price: float, side: str = "SELL",
                      quantity: float = 1.0) -> LiquidationPrint:
    return LiquidationPrint(
        symbol="BTCUSDT",
        event_time_ms=int((NOW + timedelta(minutes=minutes)).timestamp() * 1000),
        received_at=NOW + timedelta(minutes=minutes), side=side, price=price,
        quantity=quantity, payload_digest=f"p-{minutes}-{price}-{side}",
    )


def test_the_score_reads_the_same_distribution_the_heatmap_draws():
    """A6b #3, astra's repro: A [90,92] gross/consumed 100/100, B [94,96] 50/0, print at 91.

    The heat map drew ``[0, 50]`` while the score reported capture=1, precision=1, recall=1,
    error=0 and Brier=.125 — a perfect grade for a wall the surface had already withdrawn. A
    cluster consumed to zero is not on the screen and is not a prediction a later print confirms.
    """
    def sealed_cell(low, high, gross, spent):
        return LiquidationCell(
            venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
            price_bin_low=low, price_bin_high=high, leverage_bucket="mid_10_25x",
            expected_notional=gross, confidence=0.5, created_at=NOW, available_at=NOW,
            asof_decision_time=NOW, source_receipt_ids=(), decay_half_life_seconds=28800.0,
            consumed_notional=spent,
            status=CELL_STATUS_CONSUMED if spent >= gross else "open",
        )

    sealed = LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=NOW, mark=95.0,
        cells=(sealed_cell(90.0, 92.0, 100.0, 100.0), sealed_cell(94.0, 96.0, 50.0, 0.0)),
        assumptions={"coverage": {}}, policy_version=LIQUIDATION_ESTIMATE_POLICY_VERSION,
        status=ESTIMATE_STATUS_ESTIMATED, reason="assumption_conditional_estimate",
    )
    assert sealed.heatmap_value()["amounts"][0] == [0.0, 50.0]

    inside_a = LiquidationPrint(
        symbol="BTCUSDT", event_time_ms=int((NOW + timedelta(minutes=10)).timestamp() * 1000),
        received_at=NOW, side="SELL", price=91.0, quantity=1.0, payload_digest="future",
    )
    score = evaluate_liquidation_estimate(
        sealed, (inside_a,), horizon_seconds=3600, evaluated_at=NOW + timedelta(hours=1),
        atr_1h=2.0, topk=1,
    )
    assert score.capture_ratio == 0.0
    assert score.captured_notional == 0.0
    assert score.topk_precision == 0.0
    assert score.topk_recall == 0.0
    # The nearest STANDING cell is B (mid 95), four away, two ATRs.
    assert score.price_err_atr_median == pytest.approx(2.0)
    assert score.brier == pytest.approx(1.0)
    assert score.cells_scored == 1
    assert score.payload()["scored_distribution"].startswith("remaining_notional")


def test_top_k_ranks_on_what_is_left_not_on_what_the_cell_once_held():
    """Filtering the dead cells out is not enough — the RANKING has to move too.

    X once held 100 and has 10 left; Y holds all 50 of its 50. On the screen Y is the bigger
    wall, so top-1 is Y. Ranking on gross would keep pointing at X and score a print inside Y as
    a miss, which is the same gross-vs-remaining mismatch as A6b #3 one level down.
    """
    def graded(low, high, gross, spent):
        return LiquidationCell(
            venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
            price_bin_low=low, price_bin_high=high, leverage_bucket="mid_10_25x",
            expected_notional=gross, confidence=0.5, created_at=NOW, available_at=NOW,
            asof_decision_time=NOW, source_receipt_ids=(), decay_half_life_seconds=28800.0,
            consumed_notional=spent,
        )

    sealed = LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=NOW, mark=95.0,
        cells=(graded(90.0, 92.0, 100.0, 90.0), graded(94.0, 96.0, 50.0, 0.0)),
        assumptions={"coverage": {}}, policy_version=LIQUIDATION_ESTIMATE_POLICY_VERSION,
        status=ESTIMATE_STATUS_ESTIMATED, reason="assumption_conditional_estimate",
    )
    assert sealed.heatmap_value()["amounts"][0] == [10.0, 50.0]
    inside_y = LiquidationPrint(
        symbol="BTCUSDT", event_time_ms=int((NOW + timedelta(minutes=10)).timestamp() * 1000),
        received_at=NOW, side="SELL", price=95.0, quantity=1.0, payload_digest="in-y",
    )
    score = evaluate_liquidation_estimate(
        sealed, (inside_y,), horizon_seconds=3600, evaluated_at=NOW + timedelta(hours=1),
        topk=1,
    )
    assert score.cells_scored == 2
    assert score.capture_ratio == 1.0
    # Top-1 is the cell with the most LEFT, and the print landed in it.
    assert score.topk_precision == 1.0
    assert score.topk_recall == 1.0


def test_a_print_inside_a_still_standing_cell_is_still_captured():
    """The other half of the guard: scoring the remaining surface must not blind the score."""
    live = LiquidationCell(
        venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
        price_bin_low=94.0, price_bin_high=96.0, leverage_bucket="mid_10_25x",
        expected_notional=50.0, confidence=0.5, created_at=NOW, available_at=NOW,
        asof_decision_time=NOW, source_receipt_ids=(), decay_half_life_seconds=28800.0,
    )
    sealed = LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=NOW, mark=95.0, cells=(live,),
        assumptions={"coverage": {}}, policy_version=LIQUIDATION_ESTIMATE_POLICY_VERSION,
        status=ESTIMATE_STATUS_ESTIMATED, reason="assumption_conditional_estimate",
    )
    hit = LiquidationPrint(
        symbol="BTCUSDT", event_time_ms=int((NOW + timedelta(minutes=10)).timestamp() * 1000),
        received_at=NOW, side="SELL", price=95.0, quantity=1.0, payload_digest="hit",
    )
    score = evaluate_liquidation_estimate(
        sealed, (hit,), horizon_seconds=3600, evaluated_at=NOW + timedelta(hours=1),
        atr_1h=2.0, topk=1,
    )
    assert score.capture_ratio == 1.0
    assert score.topk_precision == 1.0
    assert score.cells_scored == 1


def test_an_estimate_cannot_be_scored_before_its_horizon_closes():
    result = estimate()
    with pytest.raises(ValueError, match="before its horizon closes"):
        evaluate_liquidation_estimate(
            result, (), horizon_seconds=3600, evaluated_at=NOW + timedelta(minutes=59),
        )


def test_a_print_outside_the_horizon_is_refused_rather_than_silently_dropped():
    result = estimate()
    later = NOW + timedelta(hours=2)
    with pytest.raises(ValueError, match="outside the estimate horizon"):
        evaluate_liquidation_estimate(
            result, (liquidation_print(90, MARK * 0.95),),
            horizon_seconds=3600, evaluated_at=later,
        )
    with pytest.raises(ValueError, match="outside the estimate horizon"):
        evaluate_liquidation_estimate(
            result, (liquidation_print(-5, MARK * 0.95),),
            horizon_seconds=3600, evaluated_at=later,
        )


def test_capture_ratio_is_measured_inside_the_sample_and_labelled_as_such():
    result = estimate()
    inside = min(result.cells, key=lambda item: item.expected_notional * -1)
    hit = liquidation_print(10, inside.price_bin_mid,
                            side="SELL" if inside.side == SIDE_LONG_LIQ else "BUY")
    miss = liquidation_print(20, MARK * 0.5, side="SELL", quantity=2.0)
    score = evaluate_liquidation_estimate(
        result, (hit, miss), horizon_seconds=3600, evaluated_at=NOW + timedelta(hours=1),
        atr_1h=400.0,
    )
    assert score.prints_observed == 2
    assert score.captured_notional == pytest.approx(hit.notional_usdt)
    assert score.capture_ratio == pytest.approx(
        hit.notional_usdt / (hit.notional_usdt + miss.notional_usdt)
    )
    assert score.denominator_basis == FORCE_ORDER_DENOMINATOR_BASIS
    payload = score.payload()
    # The stream is a sample: the observed count bounds from below and nothing bounds it above.
    assert payload["prints_lower_bound"] == 2 and payload["prints_upper_bound"] is None
    assert 0.0 <= score.brier <= 1.0
    assert score.price_err_atr_median is not None
    assert score.sampling_saturation == pytest.approx(2 / 3600)


def test_an_empty_horizon_reports_no_ratio_instead_of_a_zero():
    score = evaluate_liquidation_estimate(
        estimate(), (), horizon_seconds=3600, evaluated_at=NOW + timedelta(hours=1)
    )
    assert score.prints_observed == 0
    assert score.capture_ratio is None
    assert score.topk_recall is None


def test_a_print_from_another_symbol_is_refused():
    other = LiquidationPrint(
        symbol="ETHUSDT", event_time_ms=int((NOW + timedelta(minutes=5)).timestamp() * 1000),
        received_at=NOW + timedelta(minutes=5), side="SELL", price=3000.0, quantity=1.0,
        payload_digest="other",
    )
    with pytest.raises(ValueError, match="does not match the estimate"):
        evaluate_liquidation_estimate(
            estimate(), (other,), horizon_seconds=3600, evaluated_at=NOW + timedelta(hours=1)
        )
