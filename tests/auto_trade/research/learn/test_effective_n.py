from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution_costs import (
    PassiveEntrySample,
    RoundTripCostRates,
    compare_entry_execution_cost,
)
from auto_trade.research.learn.effective_n import (
    EffectiveObservation,
    effective_sample_size,
    minimum_passive_sample_count,
    passive_fill_statistics,
)
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 17, 10, tzinfo=timezone.utc)


def _observation(
    position_id: str,
    net_r: float,
    opened_at: datetime,
    closed_at: datetime,
    cluster: str,
) -> EffectiveObservation:
    return EffectiveObservation(
        position_id=position_id,
        net_r=net_r,
        opened_at=opened_at,
        closed_at=closed_at,
        correlation_cluster=cluster,
    )


def test_effective_n_attenuates_temporal_dependence_and_concurrency():
    concurrent = (
        _observation("p1", 0.1, NOW, NOW + timedelta(hours=1), "btc-beta"),
        _observation("p2", 0.2, NOW, NOW + timedelta(hours=1), "btc-beta"),
    )
    assert effective_sample_size(concurrent) == pytest.approx(1.0)

    sequential = tuple(
        _observation(
            f"p{index}",
            float(index),
            NOW + timedelta(hours=index * 2),
            NOW + timedelta(hours=index * 2 + 1),
            f"cluster-{index}",
        )
        for index in range(1, 5)
    )
    result = effective_sample_size(sequential)
    assert 1.0 < result < len(sequential)


def test_effective_observation_refuses_invalid_time_and_numeric_inputs():
    with pytest.raises(ValueError, match="closed_at"):
        _observation("p1", 0.1, NOW, NOW - timedelta(seconds=1), "btc-beta")
    with pytest.raises(ValueError, match="finite"):
        _observation("p1", float("nan"), NOW, NOW, "btc-beta")


# ── S12: maker 진입 항의 원장 추정 ─────────────────────────────────────────────────────


def _sample(
    index: int,
    *,
    requested: float = 1.0,
    filled: float = 1.0,
    limit: float = 100.0,
    markout: float | None = -3.0,
    fallback: float | None = None,
):
    return PassiveEntrySample(
        client_order_id=f"coid-{index}",
        side=Side.LONG,
        requested_quantity=requested,
        filled_quantity=filled,
        limit_price=limit,
        worst_markout_bps=markout,
        fallback_taker_price=fallback,
    )


def test_minimum_sample_count_preserves_the_legacy_alpha_parameterization():
    # 기존 하한 산술을 보존한다. 종속 주문·부분체결·비용의 alpha 신뢰도 검증은 아니다.
    assert minimum_passive_sample_count(0.0125) == 7
    assert minimum_passive_sample_count(0.5) == 1
    assert minimum_passive_sample_count(0.001) == 10


def test_sample_below_the_derived_floor_is_unmeasured():
    floor = minimum_passive_sample_count()
    rows = tuple(_sample(index) for index in range(floor - 1))
    assert passive_fill_statistics(rows) is None


def test_full_fill_cohort_measures_probability_and_adverse_selection():
    rows = tuple(_sample(index, markout=-4.0) for index in range(8))
    stats = passive_fill_statistics(rows)
    assert stats is not None
    assert stats.sample_count == 8
    assert stats.fill_probability == pytest.approx(1.0)
    assert stats.adverse_selection_bps == pytest.approx(4.0)
    # 미체결이 하나도 없으면 대기손실 표본도 없다 — 0 은 "관측 없음"이지 "손실 없음"이 아니고,
    # 이 경우 p == 1 이라 비교식이 대기 분기 자체를 쓰지 않는다.
    assert stats.wait_loss_bps == pytest.approx(0.0)


def test_partial_cohort_measures_the_realized_wait_loss():
    rows = tuple(_sample(index, markout=-2.0) for index in range(4)) + tuple(
        _sample(index, filled=0.0, markout=None, fallback=100.1)
        for index in range(4, 8)
    )
    stats = passive_fill_statistics(rows)
    assert stats is not None
    assert stats.fill_probability == pytest.approx(0.5)
    assert stats.adverse_selection_bps == pytest.approx(2.0)
    # limit 100.0 -> taker 100.1 = 10bps 를 더 냈다(LONG).
    assert stats.wait_loss_bps == pytest.approx(10.0)


def test_unfilled_cohort_without_a_fallback_observation_is_unmeasured():
    # 미체결이 있는데 폴백 체결가가 하나도 없으면 대기손실을 잴 수 없다 -> 값을 지어내지 않고
    # 통째로 None(=미측정=현행 taker).
    rows = tuple(_sample(index, filled=0.0, markout=None) for index in range(8))
    assert passive_fill_statistics(rows) is None


def test_filled_cohort_without_markout_observation_is_unmeasured():
    rows = tuple(_sample(index, markout=None) for index in range(8))
    assert passive_fill_statistics(rows) is None


def test_favourable_markout_contributes_zero_adverse_selection():
    # 유리한 markout 은 음의 비용이 아니라 0 이다 — 역선택은 비용 항이라 부호를 뒤집지 않는다.
    rows = tuple(_sample(index, markout=+5.0) for index in range(8))
    stats = passive_fill_statistics(rows)
    assert stats is not None
    assert stats.adverse_selection_bps == pytest.approx(0.0)


def test_short_side_wait_loss_is_direction_aware():
    sample = _sample(1, filled=0.0, markout=None, fallback=99.9)
    short = replace(sample, side=Side.SHORT)
    # SHORT 은 팔아야 하므로 더 낮은 가격에 체결되는 것이 불리하다.
    assert short.realized_wait_loss_bps == pytest.approx(10.0)
    assert sample.realized_wait_loss_bps == pytest.approx(0.0)


def _compare_passive_statistics(statistics, *, limit_price=999.0):
    return compare_entry_execution_cost(
        side=Side.LONG,
        bid_price=999.0,
        ask_price=1001.0,
        limit_price=limit_price,
        rates=RoundTripCostRates(fee_leg_fraction=0.0, latency_leg_fraction=0.0),
        maker_fee_leg_fraction=0.0,
        taker_impact_quote=0.0,
        statistics=statistics,
    )


@pytest.mark.parametrize("term", ["adverse_selection_bps", "wait_loss_bps"])
@pytest.mark.parametrize(
    "small_cost,large_cost,passive_is_cheaper", [(30.0, 0.0, True), (0.0, 100.0, False)]
)
def test_quantity_weighting_reverses_the_order_mean_selection(
    term, small_cost, large_cost, passive_is_cheaper
):
    rows = tuple(
        _sample(
            index,
            requested=2.0 if index < 7 else 100.0,
            filled=1.0 if index < 7 else 50.0,
            markout=-cost if term == "adverse_selection_bps" else 0.0,
            fallback=100.0 + cost / 100.0 if term == "wait_loss_bps" else 100.0,
        )
        for index, cost in enumerate([small_cost] * 7 + [large_cost])
    )
    statistics = passive_fill_statistics(rows)
    assert statistics is not None
    assert statistics.fill_probability == pytest.approx(0.5)
    assert getattr(statistics, term) == pytest.approx(
        (7.0 * small_cost + 50.0 * large_cost) / 57.0
    )
    comparison = _compare_passive_statistics(statistics)
    assert comparison.passive_is_cheaper is passive_is_cheaper
    order_mean = replace(statistics, **{term: (7.0 * small_cost + large_cost) / 8.0})
    assert _compare_passive_statistics(order_mean).passive_is_cheaper is not passive_is_cheaper


def test_splitting_an_order_preserves_exposure_weighted_costs_and_selection():
    small = tuple(
        _sample(index, requested=2.0, filled=0.25, markout=-1.0, fallback=100.02)
        for index in range(7)
    )
    large = _sample(7, requested=100.0, filled=80.0, markout=-30.0, fallback=100.5)
    original = passive_fill_statistics(small + (large,))
    split = passive_fill_statistics(
        small
        + tuple(
            replace(
                large,
                client_order_id=f"split-{index}",
                requested_quantity=10.0,
                filled_quantity=8.0,
            )
            for index in range(10)
        )
    )
    assert original is not None and split is not None
    assert original.sample_count == 8
    assert split.sample_count == 17  # Raw count changes; independence is not established.
    assert original.fill_probability == pytest.approx(81.75 / 114.0)
    assert original.adverse_selection_bps == pytest.approx(2401.75 / 81.75)
    assert original.wait_loss_bps == pytest.approx(1024.5 / 32.25)
    for term in ("fill_probability", "adverse_selection_bps", "wait_loss_bps"):
        assert getattr(split, term) == pytest.approx(getattr(original, term))
    original_comparison = _compare_passive_statistics(original)
    split_comparison = _compare_passive_statistics(split)
    assert split_comparison.expected_maker_cost_bps == pytest.approx(
        original_comparison.expected_maker_cost_bps
    )
    assert split_comparison.passive_is_cheaper == original_comparison.passive_is_cheaper


@pytest.mark.parametrize("side,initial,fallback,expected_wait", [
    (Side.LONG, 101.0, 103.0, 202.0),
    (Side.SHORT, 99.0, 97.0, 198.0),
    (Side.LONG, 101.0, 100.0, 0.0),
    (Side.SHORT, 99.0, 100.0, 0.0),
])
def test_normalized_sample_adverse_and_incremental_wait_use_decision_mid(side, initial, fallback, expected_wait):
    row = replace(_sample(0, requested=2, filled=1, limit=80, markout=-25, fallback=fallback),
                  side=side, decision_mid_price=100, initial_taker_price=initial, taker_fee_rate=0.01)
    assert row.adverse_selection_bps == pytest.approx(20)
    assert row.realized_wait_loss_bps == pytest.approx(expected_wait)
    stats = passive_fill_statistics((row,) * 8)
    assert stats.adverse_selection_bps == pytest.approx(20)
    assert stats.wait_loss_bps == pytest.approx(expected_wait)


def test_normalized_quantities_preserve_weighting_after_split():
    small = replace(_sample(0, requested=2, filled=1, limit=80, markout=-25, fallback=103),
                    decision_mid_price=100, initial_taker_price=101, taker_fee_rate=0.01)
    large = replace(small, requested_quantity=100, filled_quantity=75, worst_markout_bps=-50)
    original = passive_fill_statistics((small,) * 7 + (large,))
    split = passive_fill_statistics((small,) * 7 + (replace(large, requested_quantity=10, filled_quantity=7.5),) * 10)
    for name in ("fill_probability", "adverse_selection_bps", "wait_loss_bps"):
        assert getattr(original, name) == pytest.approx(getattr(split, name))
    assert original.adverse_selection_bps == pytest.approx((7 * 20 + 75 * 40) / 82)


@pytest.mark.parametrize("field", ["decision_mid_price", "initial_taker_price", "taker_fee_rate"])
@pytest.mark.parametrize("value", [None, True, float("nan"), float("inf"), "1"])
def test_incomplete_normalized_contract_never_silently_becomes_legacy(field, value):
    row = replace(_sample(0, requested=2, fallback=103), decision_mid_price=100,
                  initial_taker_price=101, taker_fee_rate=0.001)
    row = replace(row, **{field: value})
    assert row.cost_basis == "decision_mid_incremental"
    assert passive_fill_statistics((row,) * 8) is None


def test_normalized_zero_exposure_and_explicit_legacy_mixing():
    row = replace(_sample(0), limit_price=80, worst_markout_bps=-25,
                  decision_mid_price=100)
    stats = passive_fill_statistics((row,) * 8)
    assert stats.adverse_selection_bps == 20 and stats.wait_loss_bps == 0
    assert passive_fill_statistics((row,) * 7 + (_sample(1),)) is None
    zero = replace(row, filled_quantity=0, worst_markout_bps=None, limit_price=None,
                   initial_taker_price=101, fallback_taker_price=101, taker_fee_rate=0.001)
    stats = passive_fill_statistics((zero,) * 8)
    assert stats.adverse_selection_bps == 0 and stats.wait_loss_bps == 0
    legacy = _sample(0, filled=0, fallback=101)
    assert legacy.cost_basis == "legacy_limit_upper_proxy"
    assert legacy.realized_wait_loss_bps == 100


@pytest.mark.parametrize("field", ["worst_markout_bps", "fallback_taker_price", "limit_price"])
@pytest.mark.parametrize("missing", [None, float("nan"), float("inf"), -float("inf")])
def test_one_missing_positive_exposure_cost_makes_the_cohort_unmeasured(field, missing):
    rows = tuple(_sample(index, requested=2.0, fallback=100.1) for index in range(8))
    assert passive_fill_statistics(rows) is not None
    mixed = (replace(rows[0], **{field: missing}),) + rows[1:]
    assert passive_fill_statistics(mixed) is None
    assert passive_fill_statistics(tuple(reversed(mixed))) is None


@pytest.mark.parametrize("field", ["limit_price", "fallback_taker_price"])
@pytest.mark.parametrize("price", [0.0, -1.0])
def test_nonpositive_wait_prices_are_unmeasured(field, price):
    rows = tuple(_sample(index, requested=2.0, fallback=100.1) for index in range(8))
    assert passive_fill_statistics((replace(rows[0], **{field: price}),) + rows[1:]) is None


@pytest.mark.parametrize("filled", [0.0, 1.0])
@pytest.mark.parametrize("irrelevant", [None, float("nan"), float("inf"), -float("inf"), 1e6])
def test_zero_exposure_cost_fields_are_ignored(filled, irrelevant):
    rows = tuple(
        _sample(
            index,
            filled=filled,
            markout=-4.0 if filled else irrelevant,
            fallback=irrelevant if filled else 100.1,
            limit=float("nan") if filled else 100.0,
        )
        for index in range(8)
    )
    statistics = passive_fill_statistics(rows)
    assert statistics is not None
    assert statistics.fill_probability == pytest.approx(filled)
    assert statistics.adverse_selection_bps == pytest.approx(4.0 if filled else 0.0)
    assert statistics.wait_loss_bps == pytest.approx(0.0 if filled else 10.0)


@pytest.mark.parametrize("field", ["requested_quantity", "filled_quantity"])
@pytest.mark.parametrize("invalid", [None, "1", True, -1.0, float("nan"), float("inf"), -float("inf")])
def test_invalid_sample_quantities_raise_value_error(field, invalid):
    with pytest.raises(ValueError, match=field):
        replace(_sample(0), **{field: invalid})


@pytest.mark.parametrize("requested,filled", [(0.0, 0.0), (1.0, 1.001)])
def test_nonpositive_requests_and_overfills_are_not_clamped(requested, filled):
    with pytest.raises(ValueError, match="quantity"):
        _sample(0, requested=requested, filled=filled)


def test_nonfinite_derived_wait_loss_is_unmeasured():
    rows = tuple(_sample(index, requested=2.0, fallback=100.1) for index in range(8))
    extreme = replace(rows[0], limit_price=1e-308, fallback_taker_price=1e308)
    assert passive_fill_statistics((extreme,) + rows[1:]) is None


def test_nonfinite_aggregate_quantity_is_unmeasured():
    rows = tuple(_sample(index, requested=1e308, filled=1e308) for index in range(8))
    assert passive_fill_statistics(rows) is None


def test_weighted_mean_avoids_overflow_in_quantity_times_cost():
    rows = tuple(
        _sample(index, requested=1e200, filled=1e200, markout=-1e200)
        for index in range(8)
    )
    statistics = passive_fill_statistics(rows)
    assert statistics is not None
    assert statistics.adverse_selection_bps == pytest.approx(1e200)


@pytest.mark.parametrize(
    "term,large_cost,small_cost,weighted_cost,old_expected,new_expected,passive_wins",
    [
        ("adverse_selection_bps", 20.0, 0.0, 18.8, 45.0 / 7.0, 14.4, False),
        ("wait_loss_bps", 0.0, 30.0, 1.8, 125.0 / 7.0, 5.9, True),
    ],
)
def test_review_188_vs_six_2_unit_orders_reverse_the_cost_selection(
    term, large_cost, small_cost, weighted_cost, old_expected, new_expected, passive_wins
):
    # Review counterexamples: T=10, M=0, total requested=200, filled=residual=100.
    rows = tuple(
        _sample(
            index,
            requested=188.0 if index == 0 else 2.0,
            filled=94.0 if index == 0 else 1.0,
            markout=-cost if term == "adverse_selection_bps" else 0.0,
            fallback=100.0 + cost / 100.0 if term == "wait_loss_bps" else 100.0,
        )
        for index, cost in enumerate([large_cost] + [small_cost] * 6)
    )
    statistics = passive_fill_statistics(rows)
    assert statistics is not None
    assert statistics.sample_count == minimum_passive_sample_count() == 7
    assert statistics.fill_probability == 0.5
    assert getattr(statistics, term) == pytest.approx(weighted_cost)
    weighted = _compare_passive_statistics(statistics, limit_price=1000.0)
    order_mean = replace(statistics, **{term: (large_cost + 6 * small_cost) / 7})
    old = _compare_passive_statistics(order_mean, limit_price=1000.0)
    assert weighted.taker_cost_bps == 10.0
    assert weighted.maker_filled_cost_bps == 0.0
    assert weighted.expected_maker_cost_bps == pytest.approx(new_expected)
    assert old.expected_maker_cost_bps == pytest.approx(old_expected)
    assert weighted.passive_is_cheaper is passive_wins
    assert old.passive_is_cheaper is not passive_wins


@pytest.mark.parametrize(
    "filled,adverse,wait,expected,budget,cheaper,not_worse",
    [
        (0.0, 0.0, 0.0, 10.0, 0.0, False, True),
        (0.0, 0.0, 10.0, 20.0, 0.0, False, False),
        (1.0, 0.0, 0.0, 0.0, None, True, True),
        (1.0, 10.0, 0.0, 10.0, None, False, True),
        (1.0, 20.0, 0.0, 20.0, None, False, False),
        (0.5, 10.0, 0.0, 10.0, 0.0, False, True),
        (0.5, 10.0, 10.0, 15.0, 0.0, False, False),
        (0.5, 20.0, 0.0, 15.0, 0.0, False, False),
        (0.5, 0.0, 10.0, 10.0, 10.0, False, True),
    ],
)
def test_probability_endpoints_ties_and_nonpositive_net_edge_semantics(
    filled, adverse, wait, expected, budget, cheaper, not_worse
):
    # Prices give T=10 and M=0 exactly; the wait observations use exact integer prices too.
    # Eight rows give exact binary weights, isolating ties from estimator roundoff (e.g. 1/7).
    rows = tuple(
        _sample(
            index,
            filled=filled,
            markout=-adverse if filled else None,
            limit=1000.0,
            fallback=1000.0 + wait / 10.0 if filled < 1 else None,
        )
        for index in range(8)
    )
    statistics = passive_fill_statistics(rows)
    assert statistics is not None
    comparison = _compare_passive_statistics(statistics, limit_price=1000.0)
    assert comparison.expected_maker_cost_bps == expected
    assert comparison.wait_loss_budget_bps == budget
    assert comparison.wait_loss_budget_quote == (None if budget is None else budget / 10.0)
    assert comparison.passive_is_cheaper is cheaper
    assert comparison.passive_is_not_worse is not_worse
