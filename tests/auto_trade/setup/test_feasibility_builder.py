from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.models import BookLevel, OrderBookSnapshot
from auto_trade.setup.feasibility import FeasibilityQuality
from auto_trade.setup.feasibility_builder import (
    BOOTSTRAP_ADVERSE_SELECTION_R,
    BOOTSTRAP_GAP_THROUGH_R,
    build_execution_feasibility,
)
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)
PROV = ("binance_usdm_public_rest",)


def _book(*, bids, asks) -> OrderBookSnapshot:
    return OrderBookSnapshot(
        last_update_id=1,
        bids=tuple(BookLevel(price, qty) for price, qty in bids),
        asks=tuple(BookLevel(price, qty) for price, qty in asks),
    )


def _deep_book() -> OrderBookSnapshot:
    # Ample depth on both sides so a modest assumed_notional fills near the touch.
    return _book(
        bids=[(99.9, 50.0), (99.8, 50.0), (99.7, 50.0)],
        asks=[(100.1, 50.0), (100.2, 50.0), (100.3, 50.0)],
    )


def _build(**overrides):
    values = dict(
        scenario_id="scenario-1",
        side=Side.LONG,
        best_bid=99.9,
        best_ask=100.1,
        book=_deep_book(),
        risk_per_unit=10.0,
        assumed_notional=1000.0,
        as_of=NOW,
        expires_at=NOW + timedelta(seconds=30),
        provenance=PROV,
    )
    values.update(overrides)
    return build_execution_feasibility(**values)


def test_healthy_book_produces_a_valid_usable_feasibility():
    feasibility = _build()
    assert feasibility.quality is FeasibilityQuality.VALID
    assert feasibility.usable(NOW)
    # Full 0.20 spread over a 10.0 risk-per-unit -> 0.02 R.
    assert feasibility.spread_r == pytest.approx(0.02)
    assert feasibility.capacity_notional > 0
    assert feasibility.capacity_notional <= feasibility.assumed_notional


def test_conservative_cost_tail_is_the_sum_of_its_four_components():
    feasibility = _build()
    assert feasibility.conservative_cost_tail_r == pytest.approx(
        feasibility.spread_r
        + feasibility.impact_tail_r
        + feasibility.adverse_selection_r
        + feasibility.gap_through_r
    )
    # Cost is biased high: the constant adverse + gap floors alone keep the tail
    # strictly positive even when the book is deep enough for zero measured impact.
    assert feasibility.conservative_cost_tail_r >= (
        BOOTSTRAP_ADVERSE_SELECTION_R + BOOTSTRAP_GAP_THROUGH_R
    )
    assert feasibility.impact_tail_r >= feasibility.expected_impact_r


def test_capacity_is_the_participation_capped_share_of_visible_depth():
    # Thin book: total ask notional = 100.1 * 1.0 = 100.1; at a 0.10 participation cap
    # the usable capacity is ~10.01, well under the 1000 assumed notional -> "thin".
    feasibility = _build(
        book=_book(bids=[(99.9, 1.0)], asks=[(100.1, 1.0)]),
        participation_cap=0.10,
    )
    assert feasibility.capacity_notional == pytest.approx(0.10 * 100.1)
    assert feasibility.liquidity_state == "thin"
    assert feasibility.usable(NOW)


def test_deeper_fills_raise_expected_impact_above_zero():
    # Force the fill to walk past the touch: tiny touch level + large capacity share.
    feasibility = _build(
        book=_book(
            bids=[(99.9, 100.0)],
            asks=[(100.1, 0.5), (101.0, 100.0)],
        ),
        assumed_notional=5000.0,
        participation_cap=1.0,
    )
    assert feasibility.expected_impact_r > 0
    assert feasibility.impact_tail_r == pytest.approx(feasibility.expected_impact_r * 3.0)


def test_short_entry_walks_the_bid_side():
    feasibility = _build(side=Side.SHORT)
    assert feasibility.quality is FeasibilityQuality.VALID
    assert feasibility.usable(NOW)


def test_crossed_touch_grades_unusable():
    feasibility = _build(best_bid=100.2, best_ask=100.1)
    assert feasibility.quality is FeasibilityQuality.UNUSABLE
    assert not feasibility.usable(NOW)
    assert feasibility.capacity_notional == 0.0


def test_empty_take_side_grades_unusable():
    feasibility = _build(book=_book(bids=[(99.9, 5.0)], asks=[]))
    assert feasibility.quality is FeasibilityQuality.UNUSABLE
    assert not feasibility.usable(NOW)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("risk_per_unit", 0.0),
        ("assumed_notional", 0.0),
        ("participation_cap", 0.0),
        ("participation_cap", 1.5),
        # NaN slips through a bare ``<= 0`` guard (NaN comparisons are False) and would
        # otherwise propagate as NaN into the feasibility math -> reject it explicitly.
        ("risk_per_unit", float("nan")),
        ("assumed_notional", float("nan")),
        # Same NaN-slip class on the impact-tail multiplier's bare ``< 1`` guard: NaN
        # would ride into ``impact_tail_r = expected * mult`` and propagate.
        ("impact_tail_mult", float("nan")),
        ("impact_tail_mult", 0.5),
    ),
)
def test_invalid_caller_contract_raises(field, value):
    with pytest.raises(ValueError):
        _build(**{field: value})
