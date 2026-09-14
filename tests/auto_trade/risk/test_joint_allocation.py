"""S07: correlation-aware joint allocation (R4 §2-c) — the maths, and what it must never do.

The headline contract is R4's own worked example: five opportunities with equal mean and variance
and a common correlation ``rho`` each receive about ``1/(1+4rho)`` of the independent-assumption
size ("다섯 심볼을 거래한다고 다섯 배의 독립 기회가 생기지 않습니다"). That number is asserted
here from the GENERAL solver, not a special case, because a solver that only reproduces the example
it was written against has not been tested at all.

Everything else in this file exists to keep the correction from becoming a new failure:

  * an UNMEASURED cell must not be optimized away as if it were a measured loser (R4 §15.4);
  * an absent covariance must degrade to the independent problem and SAY so, never silently;
  * the result must be byte-identical under symbol / opportunity reordering (the replay identity
    axis, ``01_flow_V3/PLAN.md:28``);
  * the arbiter's marginal charge must equal the pre-S07 standalone charge wherever the estimate is
    absent or fully correlated, so the coupling can only be as strict as the old rule or looser.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.market_view import (
    BIAS_DOWN as OBSERVE_BIAS_DOWN,
    BIAS_NEUTRAL as OBSERVE_BIAS_NEUTRAL,
    BIAS_UP as OBSERVE_BIAS_UP,
)
from auto_trade.risk.joint_allocation import (
    ALLOCATION_CAPITAL_EXHAUSTED,
    ALLOCATION_ZERO_WEIGHT,
    BIAS_DOWN,
    BIAS_NEUTRAL,
    BIAS_UP,
    AllocationBinding,
    AllocationBindingHolder,
    AllocationOpportunity,
    ConditionalInputs,
    CovarianceEstimate,
    JointAllocationPolicy,
    LegacyMembershipPolicy,
    ReturnObservation,
    absent_covariance,
    binding_of,
    conditional_mu_adjustment,
    conservative_covariance,
    effective_sample_size,
    estimate_covariance,
    solve_allocation,
    synchronized_samples,
    to_unit_risk_scale,
)

NOW = datetime(2026, 9, 8, 12, 0, tzinfo=timezone.utc)


def _equicorrelated(symbols, rho, *, variance=1.0, source="synthetic"):
    size = len(symbols)
    return CovarianceEstimate(
        symbols=tuple(symbols),
        matrix=tuple(
            tuple(variance if i == j else rho * variance for j in range(size))
            for i in range(size)
        ),
        sample_count=500,
        n_eff=300.0,
        shrinkage=0.0,
        window_start=NOW - timedelta(days=3),
        window_end=NOW,
        source=source,
    )


def _opportunity(key, symbol, *, mu_r=0.01, max_r=10.0, **kwargs):
    return AllocationOpportunity(
        key=key,
        symbol=symbol,
        side=kwargs.pop("side", "long"),
        mu_r=mu_r,
        max_r=max_r,
        setup_id=kwargs.pop("setup_id", key),
        **kwargs,
    )


# ── R4 §2-c: the 1/(1+4 rho) contraction ────────────────────────────────────────────────


@pytest.mark.parametrize("rho", [0.0, 0.4, 0.8, 0.95])
def test_five_equicorrelated_opportunities_contract_to_one_over_one_plus_four_rho(rho):
    """R4 §2-c's worked number, from the general solver.

    Derivation the assertion checks (R4 ``research.md:551-571``): with ``Sigma = s^2[(1-p)I + p J]``,
    equal ``mu``, and ``M = Sigma + mu mu^T``, symmetry gives every coordinate

        r = mu / (s^2 (1 + 4p) + 5 mu^2)

    while one opportunity alone gets ``mu / (s^2 + mu^2)``. Their ratio tends to ``1/(1+4p)`` as
    ``mu/s -> 0`` — which is R4's "작은 평균에서는 M ~= Sigma" regime, and the regime a per-unit-risk
    return vector actually lives in (a stop-out is -1R, so ``s ~ 1`` while a per-trade edge is a few
    hundredths of an R). ``mu = 0.01`` against ``s = 1`` puts the approximation error at ~5e-6.
    """
    symbols = [f"S{i}USDT" for i in range(5)]
    covariance = _equicorrelated(symbols, rho)
    opportunities = [_opportunity(f"k{i}", symbols[i]) for i in range(5)]

    joint = solve_allocation(opportunities, covariance, capital_r=1e9)
    alone = solve_allocation([opportunities[0]], covariance, capital_r=1e9)

    weights = [joint.weight_for(f"k{i}") for i in range(5)]
    assert weights == pytest.approx([weights[0]] * 5, abs=1e-9)  # symmetric input, symmetric answer

    ratio = weights[0] / alone.weight_for("k0")
    assert ratio == pytest.approx(1.0 / (1.0 + 4.0 * rho), abs=1e-3)


def test_the_headline_rho_reproduces_r4s_quoted_0_2381():
    """The exact figure R4 prints, to the digits it prints them in."""
    symbols = [f"S{i}USDT" for i in range(5)]
    covariance = _equicorrelated(symbols, 0.8)
    opportunities = [_opportunity(f"k{i}", symbols[i]) for i in range(5)]
    joint = solve_allocation(opportunities, covariance, capital_r=1e9)
    alone = solve_allocation([opportunities[0]], covariance, capital_r=1e9)
    ratio = joint.weight_for("k0") / alone.weight_for("k0")
    assert round(ratio, 4) == pytest.approx(0.2381, abs=1e-3)


def test_higher_correlation_always_means_a_smaller_allocation():
    """Monotonicity — the property that makes the correction a correction and not a coincidence."""
    symbols = [f"S{i}USDT" for i in range(5)]
    sizes = []
    for rho in (0.0, 0.3, 0.6, 0.9):
        result = solve_allocation(
            [_opportunity(f"k{i}", symbols[i]) for i in range(5)],
            _equicorrelated(symbols, rho),
            capital_r=1e9,
        )
        sizes.append(result.weight_for("k0"))
    assert sizes == sorted(sizes, reverse=True)


def test_a_short_leg_against_a_long_one_is_not_charged_as_a_doubled_bet():
    """R4 §2-c item 3: sides carry a sign, so ``D Sigma D`` makes an offsetting pair diversifying."""
    symbols = ("BTCUSDT", "ETHUSDT")
    covariance = _equicorrelated(symbols, 0.9)
    same_way = solve_allocation(
        [_opportunity("a", "BTCUSDT"), _opportunity("b", "ETHUSDT")],
        covariance,
        capital_r=1e9,
    )
    opposed = solve_allocation(
        [_opportunity("a", "BTCUSDT"), _opportunity("b", "ETHUSDT", side="short", mu_r=0.01)],
        covariance,
        capital_r=1e9,
    )
    assert opposed.weight_for("a") > same_way.weight_for("a")


def test_the_carry_has_exactly_one_owner_and_it_is_the_edge_estimate():
    """R4 §2-c item 3 — 펀딩/basis 는 이미 ``mu_r`` 안에 있다(S07 검수, quant #10).

    ``EdgeEstimate.funding_r`` 은 ``net_lcb_after_execution_cost`` 안에서 빠지고 게이트는 바로 그
    수를 ``mu_r`` 로 넘긴다. 초안의 ``funding_cost_r`` 필드는 **생산자가 0** 이었고, 누가 배선하는
    순간 같은 캐리를 두 번 물리는 자리였다 — 소유자를 하나로 두는 것이 그 이중과금의 원천 제거다.
    """
    covariance = absent_covariance("none")
    with pytest.raises(TypeError):
        _opportunity("a", "BTCUSDT", funding_cost_r=0.005)
    # The carry still moves the allocation — through mu, which is where the edge nets it.
    free = solve_allocation([_opportunity("a", "BTCUSDT")], covariance, capital_r=1e9)
    carried = solve_allocation(
        [_opportunity("a", "BTCUSDT", mu_r=0.01 - 0.005)], covariance, capital_r=1e9
    )
    assert carried.weight_for("a") < free.weight_for("a")


def test_legs_of_one_setup_share_a_single_allocation_column():
    """R4 §2-c item 4: one thesis split into two legs is not two independent bets.

    S07 검수 (Codex S2 반례): the first cut SUMMED ``mu`` over a setup's legs, so splitting one
    thesis in two roughly DOUBLED the R it received — the independent-capacity manufacturing this
    item forbids, reachable by nothing more than emitting a second leg. ``mu`` is per unit of risk
    (intensive) while the cap is room (extensive), so only the cap adds up.
    """
    covariance = absent_covariance("none")
    split = solve_allocation(
        [
            _opportunity("leg1", "BTCUSDT", max_r=1.0, setup_id="one-setup"),
            _opportunity("leg2", "BTCUSDT", max_r=1.0, setup_id="one-setup"),
        ],
        covariance,
        capital_r=1e9,
    )
    whole = solve_allocation(
        [_opportunity("solo", "BTCUSDT", max_r=2.0, setup_id="one-setup")],
        covariance,
        capital_r=1e9,
    )
    assert sum(split.weights.values()) == pytest.approx(whole.weight_for("solo"))
    # Splitting into FOUR legs does not help either.
    quartered = solve_allocation(
        [
            _opportunity(f"leg{i}", "BTCUSDT", max_r=0.5, setup_id="one-setup")
            for i in range(4)
        ],
        covariance,
        capital_r=1e9,
    )
    assert sum(quartered.weights.values()) == pytest.approx(whole.weight_for("solo"))
    # And the split is NOT worth two independent 1R bets: a second, genuinely separate setup on the
    # same symbol would be solved as its own column.
    separate = solve_allocation(
        [
            _opportunity("s1", "BTCUSDT", max_r=1.0, setup_id="setup-a"),
            _opportunity("s2", "BTCUSDT", max_r=1.0, setup_id="setup-b"),
        ],
        _equicorrelated(("BTCUSDT",), 1.0),
        capital_r=1e9,
    )
    assert len(separate.weights) + len(separate.refusals) == 2


def test_a_setup_spanning_two_symbols_is_refused_rather_than_silently_merged():
    with pytest.raises(ValueError):
        solve_allocation(
            [
                _opportunity("a", "BTCUSDT", setup_id="shared"),
                _opportunity("b", "ETHUSDT", setup_id="shared"),
            ],
            absent_covariance("none"),
            capital_r=1.0,
        )


# ── unmeasured is not measured-negative (R4 §15.4) ──────────────────────────────────────


def test_an_unmeasured_cell_keeps_its_claim_while_a_measured_loser_does_not():
    covariance = absent_covariance("none")
    explored = solve_allocation(
        [_opportunity("a", "BTCUSDT", mu_r=-0.4, max_r=1.0, explore=True)],
        covariance,
        capital_r=6.0,
    )
    measured = solve_allocation(
        [_opportunity("a", "BTCUSDT", mu_r=-0.4, max_r=1.0)], covariance, capital_r=6.0
    )
    assert explored.weight_for("a") == pytest.approx(1.0)
    assert explored.refusals == {}
    assert measured.weight_for("a") == 0.0
    assert measured.refusals == {"a": ALLOCATION_ZERO_WEIGHT}


def test_exploration_claims_over_capital_are_rationed_pro_rata_not_deleted():
    result = solve_allocation(
        [
            _opportunity("a", "BTCUSDT", max_r=4.0, explore=True),
            _opportunity("b", "ETHUSDT", max_r=2.0, explore=True),
        ],
        absent_covariance("none"),
        capital_r=3.0,
    )
    assert sum(result.weights.values()) == pytest.approx(3.0)
    assert result.weight_for("a") == pytest.approx(2.0)
    assert result.weight_for("b") == pytest.approx(1.0)


def test_an_exploration_claim_enters_the_gradient_but_never_evicts_a_measured_column():
    """탐색 청구는 최적화 대상이 아니지만 **최적해가 보는 장부의 일부**다 — 단, 한쪽 방향으로만.

    S07 검수 R2 (Codex S1). 구 계약은 "탐색이 측정 열을 줄인다"였고, 그 축소에는 하한이 없어
    얇은 엣지(μ=0.002)를 0 으로 만들었다 — 미측정 셀이 측정된 양의 엣지를 밀어내는 것은 측정 우선
    순서 자체의 위반이다. 축소가 필요하면 그 몫은 **탐색**이 진다(탐색은 1차 해가 남긴 잔여만
    받는다). 그래서 같은 방향 탐색은 측정 열을 자기 단독 최적해 아래로 내리지 못하고, 상쇄 방향
    탐색은 여전히 그 열을 **키운다** — gradient 결합이 죽은 것이 아니라 하한이 생긴 것이다.
    """
    symbols = ("BTCUSDT", "ETHUSDT")
    covariance = _equicorrelated(symbols, 0.95)
    alone = solve_allocation(
        [_opportunity("m", "ETHUSDT")], covariance, capital_r=1e9
    ).weight_for("m")
    aligned = solve_allocation(
        [
            _opportunity("m", "ETHUSDT"),
            _opportunity("x", "BTCUSDT", max_r=3.0, explore=True),
        ],
        covariance,
        capital_r=1e9,
    )
    assert aligned.weight_for("m") == pytest.approx(alone)
    assert aligned.weight_for("x") == pytest.approx(3.0)
    offsetting = solve_allocation(
        [
            _opportunity("m", "ETHUSDT"),
            _opportunity(
                "x", "BTCUSDT", max_r=3.0, side="short", explore=True
            ),
        ],
        covariance,
        capital_r=1e9,
    )
    assert offsetting.weight_for("m") > alone


def test_a_measured_positive_edge_is_never_pushed_out_by_an_exploration_claim():
    """S07 검수 (Codex ④ / quant #6 / safety F3): 미측정 셀이 측정된 엣지를 밀어내지 못한다.

    S07 초안은 미졸업 열에 자기 cap **전액을 먼저** 지급하고 남은 자본으로만 측정 열을 풀었다 —
    R4 §2-d 의 "미측정 셀 전체에 일괄 지급하지 않습니다" 정면 배치이자, 상관 최적화 자체를 우회하는
    경로다(탐색 수요가 자본을 소진하면 양의 측정 엣지가 0 을 받는다).
    """
    covariance = absent_covariance("none")
    measured = _opportunity("m", "BTCUSDT", mu_r=0.05, max_r=1.0)
    explorer = _opportunity("x", "ETHUSDT", mu_r=0.05, max_r=5.0, explore=True)
    alone = solve_allocation(
        [measured], covariance, capital_r=1.0, wealth_unit_r=0.01
    ).weight_for("m")
    assert alone > 0.0
    both = solve_allocation(
        [measured, explorer], covariance, capital_r=1.0, wealth_unit_r=0.01
    )
    assert both.weight_for("m") == pytest.approx(alone)
    # The explorer takes only what the measured solve left, and says WHY it got less.
    assert both.weight_for("x") == pytest.approx(1.0 - alone)
    assert both.allocated_r <= 1.0 + 1e-9


@pytest.mark.parametrize("covariance", [absent_covariance("none"), _equicorrelated(("BTCUSDT", "ETHUSDT"), 0.8)])
def test_a_thin_measured_edge_survives_the_post_exploration_resolve(covariance):
    """Codex R2 S1 반례: μ=0.002 측정 후보가 탐색 추가로 0.20R -> 0R 로 축출됐다.

    1차 해가 cap 에 닿지 않는 얇은 엣지에서는 pass 3(탐색 위험을 gradient 에 얹은 재해)이 그 열을
    음의 gradient 로 밀어 0 으로 만든다 — 탐색은 자기 cap 을 잔여 자본에서 다 받고, 측정된 양의
    엣지는 자리를 잃는다. 이는 ``test_a_measured_positive_edge_is_never_pushed_out_by_an_
    exploration_claim`` 이 잡지 못했다(그 fixture 의 μ=0.05 는 1차 해가 cap 에 붙어 잔여가 0 이라
    pass 3 자체가 돌지 않는다). 측정 열의 1차 해는 이제 재해의 **하한**이다.
    """
    measured = _opportunity("m", "BTCUSDT", mu_r=0.002, max_r=1.0)
    explorer = _opportunity("x", "ETHUSDT", mu_r=0.05, max_r=5.0, explore=True)
    alone = solve_allocation(
        [measured], covariance, capital_r=1.0, wealth_unit_r=0.01
    ).weight_for("m")
    assert alone > 0.0
    both = solve_allocation(
        [measured, explorer], covariance, capital_r=1.0, wealth_unit_r=0.01
    )
    assert both.weight_for("m") >= alone - 1e-9
    assert "m" not in both.refusals
    # The floor is a floor, not a licence: the book still fits inside the shared capital.
    assert both.allocated_r <= 1.0 + 1e-9


def test_capital_exhausted_by_the_measured_solve_is_named_as_such():
    """S07 검수 (quant #8): 자본 고갈을 ``zero_weight`` 로 라벨하면 후보 탓처럼 읽힌다."""
    covariance = absent_covariance("none")
    measured = _opportunity("m", "BTCUSDT", mu_r=0.05, max_r=1.0)
    explorer = _opportunity("x", "ETHUSDT", mu_r=0.05, max_r=5.0, explore=True)
    result = solve_allocation(
        [measured, explorer], covariance, capital_r=0.0, wealth_unit_r=0.01
    )
    assert result.refusals["m"] == ALLOCATION_CAPITAL_EXHAUSTED
    assert result.refusals["x"] == ALLOCATION_CAPITAL_EXHAUSTED


def test_the_shrinkage_matches_the_reference_ledoit_wolf_implementation():
    """S07 검수 (quant #14 / Codex S2): LW-2004 은 최대우도(1/n) 표본공분산 위에서 정의된다.

    반례 표본 ``(+-1, 0), (0, +-2)`` 의 수축 강도는 참조 구현(scikit-learn
    ``ledoit_wolf_shrinkage``)에서 0.944444 다. 초안은 분모를 n-1 과 n^2 로 섞어 0.590278 을
    냈다 — 같은 대상의 두 추정량을 한 비율의 분자·분모에 둔 단위 혼합이다.
    """
    rows = ((1.0, 0.0), (-1.0, 0.0), (0.0, 2.0), (0.0, -2.0))
    coordinates = tuple(NOW + timedelta(seconds=45 * i) for i in range(len(rows)))
    estimate = estimate_covariance(
        coordinates, rows, symbols=("A", "B"), source="normal"
    )
    assert estimate.shrinkage == pytest.approx(0.9444444444444444, rel=1e-9)


def test_an_incumbent_book_shrinks_a_correlated_candidate():
    """R4's ``A_t``: the free allocation is solved GIVEN what the book already holds."""
    symbols = ("BTCUSDT", "ETHUSDT")
    covariance = _equicorrelated(symbols, 0.95)
    empty = solve_allocation([_opportunity("c", "ETHUSDT")], covariance, capital_r=1e9)
    loaded = solve_allocation(
        [
            _opportunity("c", "ETHUSDT"),
            AllocationOpportunity(
                key="pos", symbol="BTCUSDT", side="long", mu_r=0.0, max_r=0.0,
                setup_id="pos", fixed_r=3.0,
            ),
        ],
        covariance,
        capital_r=1e9,
    )
    assert loaded.weight_for("c") < empty.weight_for("c")


def test_the_shared_capital_ceiling_binds_exactly_and_names_itself():
    symbols = [f"S{i}USDT" for i in range(3)]
    covariance = _equicorrelated(symbols, 0.1)
    opportunities = [_opportunity(f"k{i}", symbols[i], mu_r=0.5, max_r=5.0) for i in range(3)]
    unconstrained = solve_allocation(opportunities, covariance, capital_r=1e9)
    demand = sum(unconstrained.weights.values())
    ceiling = demand / 2.0  # a ceiling the optimum genuinely exceeds
    result = solve_allocation(opportunities, covariance, capital_r=ceiling)
    assert sum(result.weights.values()) == pytest.approx(ceiling, abs=1e-6)
    assert result.capital_r == pytest.approx(ceiling)


def test_zero_capital_refuses_with_the_capital_code():
    result = solve_allocation(
        [_opportunity("a", "BTCUSDT", mu_r=0.5)], absent_covariance("none"), capital_r=0.0
    )
    assert result.refusals == {"a": ALLOCATION_CAPITAL_EXHAUSTED}


# ── covariance estimation (R4 §2-c items 1 and 2) ───────────────────────────────────────


def _panel(rho, count=400, *, symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"), seed=11, scale=1.0):
    """A synthetic one-factor panel: ``x_i = sqrt(rho) f + sqrt(1-rho) e_i`` (unit variance)."""
    import random

    rng = random.Random(seed)
    observations = []
    for step in range(count):
        coordinate = NOW - timedelta(minutes=count - step)
        common = rng.gauss(0.0, 1.0)
        for symbol in symbols:
            value = math.sqrt(rho) * common + math.sqrt(1.0 - rho) * rng.gauss(0.0, 1.0)
            observations.append(
                ReturnObservation(symbol=symbol, coordinate=coordinate, value=value * scale)
            )
    return synchronized_samples(observations, symbols=symbols)


def test_the_estimator_recovers_a_known_correlation_and_stays_psd():
    symbols = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    coordinates, rows = _panel(0.64, symbols=symbols)
    estimate = estimate_covariance(coordinates, rows, symbols=symbols, source="normal")
    assert estimate.available
    assert estimate.correlation("BTCUSDT", "ETHUSDT") == pytest.approx(0.64, abs=0.08)
    assert 0.0 <= estimate.shrinkage <= 1.0
    assert estimate.sample_count == 400
    assert 0.0 < estimate.n_eff <= 400.0
    assert estimate.window_start is not None and estimate.window_end is not None
    # PSD: every eigenvalue non-negative (the quadratic objective is only convex if so).
    from auto_trade.risk.joint_allocation import _jacobi_eigen

    values, _ = _jacobi_eigen(estimate.matrix)
    assert min(values) >= -1e-12


def test_a_shorter_window_shrinks_harder_toward_the_identity():
    """Shrinkage is DATA-DERIVED, not a dial: less evidence claims less structure."""
    symbols = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    long_window = estimate_covariance(*_panel(0.64, 400, symbols=symbols), symbols=symbols, source="n")
    short_window = estimate_covariance(*_panel(0.64, 12, symbols=symbols), symbols=symbols, source="n")
    assert short_window.shrinkage > long_window.shrinkage


def test_a_missing_symbol_drops_the_row_instead_of_imputing_it():
    """An imputed reading would manufacture a correlation the tape never showed."""
    symbols = ("BTCUSDT", "ETHUSDT")
    observations = [
        ReturnObservation(symbol="BTCUSDT", coordinate=NOW, value=0.01),
        ReturnObservation(symbol="ETHUSDT", coordinate=NOW, value=0.02),
        ReturnObservation(symbol="BTCUSDT", coordinate=NOW + timedelta(minutes=1), value=0.03),
    ]
    coordinates, rows = synchronized_samples(observations, symbols=symbols)
    assert len(coordinates) == 1 and len(rows) == 1


def test_two_readings_claiming_one_instant_is_a_wiring_error_not_an_average():
    with pytest.raises(ValueError):
        synchronized_samples(
            [
                ReturnObservation(symbol="BTCUSDT", coordinate=NOW, value=0.01),
                ReturnObservation(symbol="BTCUSDT", coordinate=NOW, value=0.02),
            ],
            symbols=("BTCUSDT",),
        )


@pytest.mark.parametrize("count", [0, 1])
def test_too_few_rows_declares_absence_rather_than_asserting_a_covariance(count):
    symbols = ("BTCUSDT", "ETHUSDT")
    coordinates, rows = _panel(0.5, max(count, 1), symbols=symbols)
    if count == 0:
        coordinates, rows = (), ()
    else:
        coordinates, rows = coordinates[:1], rows[:1]
    estimate = estimate_covariance(coordinates, rows, symbols=symbols, source="normal")
    assert not estimate.available
    assert estimate.source.startswith("absent:")


def test_the_conservative_window_wins_and_records_that_it_was_compared():
    """R4 §2-c item 2: calm and stress are judged SEPARATELY, and the worse one governs."""
    symbols = ("BTCUSDT", "ETHUSDT")
    calm = _equicorrelated(symbols, 0.2, variance=1.0, source="normal")
    stress = _equicorrelated(symbols, 0.9, variance=4.0, source="stress")
    both_long = {"BTCUSDT": 1.0, "ETHUSDT": 1.0}
    picked = conservative_covariance(calm, stress, directions=both_long)
    assert picked.matrix == stress.matrix
    assert picked.source == "conservative:stress:over:normal"
    # ...and symmetrically, a calm window that is genuinely worse still wins.
    picked_back = conservative_covariance(stress, calm, directions=both_long)
    assert picked_back.matrix == stress.matrix


def test_the_conservative_window_is_judged_on_the_books_own_directions():
    """S07 검수 (Codex ⑤ / quant #13): 창 비교는 후보 방향 벡터 d 로 ``d^T Sigma d`` 를 잰다.

    반례(Codex): 분산 1, 상관 ∓0.9 두 창에서 **롱/숏** 조합의 책은 상관 −0.9 창에서 훨씬 위험하다
    (d=(1,−1) → 1+1+1.8 = 3.8 vs 0.2). 등가중 **롱** 분산으로 비교하면 정확히 반대 창(+0.9)을
    "보수적"이라며 고르고, 그 창에서 푼 해는 실제 방향 위험을 제한하지 못한다.
    """
    symbols = ("BTCUSDT", "ETHUSDT")
    negative = _equicorrelated(symbols, -0.9, source="normal")
    positive = _equicorrelated(symbols, 0.9, source="stress")
    long_short = {"BTCUSDT": 1.0, "ETHUSDT": -1.0}
    picked = conservative_covariance(negative, positive, directions=long_short)
    assert picked.correlation("BTCUSDT", "ETHUSDT") == pytest.approx(-0.9)
    # The same pair of windows, read by an all-LONG book, picks the other one.
    both_long = {"BTCUSDT": 1.0, "ETHUSDT": 1.0}
    assert conservative_covariance(
        negative, positive, directions=both_long
    ).correlation("BTCUSDT", "ETHUSDT") == pytest.approx(0.9)


def test_an_unavailable_window_simply_loses_to_the_measured_one():
    symbols = ("BTCUSDT", "ETHUSDT")
    calm = _equicorrelated(symbols, 0.2, source="normal")
    directions = {"BTCUSDT": 1.0, "ETHUSDT": 1.0}
    picked = conservative_covariance(
        calm, absent_covariance("stress_no_returns"), directions=directions
    )
    assert picked.matrix == calm.matrix and picked.source.endswith(":sole")
    assert not conservative_covariance(
        absent_covariance("a"), absent_covariance("b"), directions=directions
    ).available


def test_unit_risk_rescaling_puts_sigma_and_mu_in_the_same_coordinates():
    """S07 검수 (Codex ③ / quant #2): Σ 는 한 스캔 주기의 분수 가격수익, μ 는 거래당 R — 그대로
    더할 수 없다.

    ``M = Σ + μμ^T`` 에서 Σ(≈3e-7)가 μμ^T(≈1e-4)에 눌리면 ρ 의존이 사라진다. 심볼 수익을 그
    후보의 위험단위(S03 R 분모)로 나누는 변환은 대각을 **그 다리 자신의 선언 단위**(스톱에서
    −1R)로 만드는 연산이고, 그 좌표에서 남는 측정치는 상관이다.
    """
    units = {"BTCUSDT": 0.01, "ETHUSDT": 0.01}
    price_sigma = _equicorrelated(("BTCUSDT", "ETHUSDT"), 0.8, variance=3e-7)
    scaled = to_unit_risk_scale(price_sigma, risk_units=units)
    assert scaled.matrix[0][0] == pytest.approx(1.0)
    assert scaled.matrix[1][1] == pytest.approx(1.0)
    # correlation is unit-free and must survive the rescale exactly
    assert scaled.correlation("BTCUSDT", "ETHUSDT") == pytest.approx(0.8)
    assert scaled.source.endswith(":unit-risk")
    # A symbol with no dispersion carries no correlation information and is dropped.
    mixed = CovarianceEstimate(
        symbols=("BTCUSDT", "ETHUSDT"),
        matrix=((3e-7, 0.0), (0.0, 0.0)),
        sample_count=100,
        n_eff=80.0,
        shrinkage=0.1,
        window_start=NOW - timedelta(hours=1),
        window_end=NOW,
        source="normal",
    )
    assert to_unit_risk_scale(mixed, risk_units=units).symbols == ("BTCUSDT",)
    # A symbol whose R denominator is unknown is dropped too: the solver's own unmeasured path
    # charges it at the declared unit rather than this function asserting a denominator.
    assert to_unit_risk_scale(
        price_sigma, risk_units={"BTCUSDT": 0.01}
    ).symbols == ("BTCUSDT",)


def test_the_risk_unit_denominator_is_the_geometry_stop_distance():
    """Codex R2 S1 반례: 가격분산 4e-4 · 손절폭 1% 면 R 분산은 **4** 이지 1 이 아니다.

    구 구현은 심볼을 **자기 표준편차**로 나눠 대각을 항상 1 로 만들었다(상관행렬) — 손절폭이
    한 주기 변동보다 좁아 R 분산이 1 을 넘는 국면에서 위험을 그만큼 과소계상한다. 분모는
    S03 경제기하의 R 분모(``|사이징 좌표 − 무장 스톱| / 가격``)여야 한다.
    """
    price_sigma = _equicorrelated(("BTCUSDT", "ETHUSDT"), 0.8, variance=4e-4)
    scaled = to_unit_risk_scale(
        price_sigma, risk_units={"BTCUSDT": 0.01, "ETHUSDT": 0.01}
    )
    assert scaled.matrix[0][0] == pytest.approx(4.0)
    assert scaled.matrix[1][1] == pytest.approx(4.0)
    assert scaled.matrix[0][1] == pytest.approx(0.8 * 4.0)
    # The correlation is unchanged by a positive congruence transform.
    assert scaled.correlation("BTCUSDT", "ETHUSDT") == pytest.approx(0.8)
    # A WIDER stop is a bigger risk unit, so the same tape is fewer R of variance.
    wider = to_unit_risk_scale(
        price_sigma, risk_units={"BTCUSDT": 0.04, "ETHUSDT": 0.04}
    )
    assert wider.matrix[0][0] == pytest.approx(1.0)
    assert wider.matrix[0][0] < scaled.matrix[0][0]


def test_a_risk_unit_wider_than_the_tape_never_falls_below_the_declared_unit():
    """미측정 열이 받는 선언 단위(스톱에서 −1R = 분산 1)보다 낮게 내려가지 않는다.

    한 스캔 주기의 가격분산을 거래 한 건의 R 분산으로 환산하려면 보유 horizon 이 필요한데 이
    저장소엔 그 SSOT 가 없다(모듈 docstring 의 미생산 항). 측정 분산이 선언 단위를 밑돌면 그것은
    horizon 이 짧아서지 위험이 작아서가 아니므로, 그 방향으로는 승인 수량을 키우지 않는다.
    """
    price_sigma = _equicorrelated(("BTCUSDT", "ETHUSDT"), 0.8, variance=3e-7)
    scaled = to_unit_risk_scale(
        price_sigma, risk_units={"BTCUSDT": 1.0, "ETHUSDT": 1.0}
    )
    assert scaled.matrix[0][0] == pytest.approx(1.0)
    assert scaled.correlation("BTCUSDT", "ETHUSDT") == pytest.approx(0.8)


def test_unit_risk_rescaling_makes_the_correlation_bind_the_solution():
    """The consequence: at price scale the ρ discount is inert; in R coordinates it binds."""
    symbols = tuple(f"S{i}USDT" for i in range(5))
    opportunities = [
        _opportunity(f"k{i}", symbols[i], mu_r=0.05, max_r=10.0) for i in range(5)
    ]
    price_low = _equicorrelated(symbols, 0.0, variance=3e-7)
    price_high = _equicorrelated(symbols, 0.8, variance=3e-7)
    units = {symbol: 0.01 for symbol in symbols}
    raw_low = solve_allocation(opportunities, price_low, capital_r=1e9)
    raw_high = solve_allocation(opportunities, price_high, capital_r=1e9)
    # Price-scale Σ: μμ^T dominates, so ρ barely moves the answer.
    assert raw_high.weight_for("k0") / raw_low.weight_for("k0") > 0.9
    scaled_low = solve_allocation(
        opportunities,
        to_unit_risk_scale(price_low, risk_units=units),
        capital_r=1e9,
        wealth_unit_r=0.01,
    )
    scaled_high = solve_allocation(
        opportunities,
        to_unit_risk_scale(price_high, risk_units=units),
        capital_r=1e9,
        wealth_unit_r=0.01,
    )
    assert scaled_high.weight_for("k0") / scaled_low.weight_for("k0") == pytest.approx(
        1.0 / (1.0 + 4.0 * 0.8), rel=0.02
    )


def test_the_wealth_unit_keeps_the_solution_in_trade_sized_r():
    """S07 검수 (Codex ③) — ``r^T X`` in R4's objective is a WEALTH return, not an R count.

    With a unit diagonal and ``mu`` ~ 0.05R, omitting the conversion solves ``r ~ mu`` = 5% of ONE
    trade's risk — dust that every economic floor would refuse. One R is
    ``exposure_unit_r_fraction`` of equity, so the quadratic term carries that factor and the
    solution comes out in trade-sized R.
    """
    opportunity = _opportunity("k", "BTCUSDT", mu_r=0.05, max_r=100.0)
    identity = _equicorrelated(("BTCUSDT",), 0.0, variance=1.0)
    dust = solve_allocation([opportunity], identity, capital_r=1e9)
    sized = solve_allocation(
        [opportunity], identity, capital_r=1e9, wealth_unit_r=0.01
    )
    # ``M = 1 + mu^2`` exactly, so both are the closed form to within the mu^2 term.
    assert dust.weight_for("k") == pytest.approx(0.05 / 1.0025, rel=1e-9)
    assert sized.weight_for("k") == pytest.approx(0.05 / 0.010025, rel=1e-9)
    assert sized.weight_for("k") == pytest.approx(100.0 * dust.weight_for("k"), rel=1e-9)


def test_an_unmeasured_pair_is_charged_as_maximally_risk_adding():
    """S07 검수 (safety F9): 측정 안 된 상관은 0(독립)이 아니라 **최대로 위험을 더하는** 쪽이다.

    독립 가정은 가장 관대한 수이고, 정확히 R4 §2-c 가 폐기하는 "다섯 심볼 = 다섯 독립 기회"다.
    롱/숏 조합으로 우회할 수도 없어야 한다(헤지의 한쪽만 남는 위험).
    """
    measured = _equicorrelated(("BTCUSDT",), 0.0, variance=1.0)
    long_long = [
        _opportunity("a", "BTCUSDT", mu_r=0.05, max_r=100.0),
        _opportunity("b", "ETHUSDT", mu_r=0.05, max_r=100.0),
    ]
    long_short = [
        _opportunity("a", "BTCUSDT", mu_r=0.05, max_r=100.0),
        _opportunity("b", "ETHUSDT", mu_r=0.05, max_r=100.0, side="short"),
    ]
    alone = solve_allocation(
        [long_long[0]], measured, capital_r=1e9, wealth_unit_r=0.01
    ).weight_for("a")
    paired = solve_allocation(
        long_long, measured, capital_r=1e9, wealth_unit_r=0.01
    ).weight_for("a")
    hedged = solve_allocation(
        long_short, measured, capital_r=1e9, wealth_unit_r=0.01
    ).weight_for("a")
    assert paired < alone
    assert hedged == pytest.approx(paired, rel=1e-9)


def test_effective_sample_size_discounts_a_serially_dependent_series():
    """Overlapping reads of one tape are not independent draws (R4 §15.4 n_eff)."""
    independent = [[float(v)] for v in (1, -1, 1, -1, 1, -1, 1, -1, 1, -1)]
    persistent = [[float(v)] for v in (1, 1, 1, 1, 1, -1, -1, -1, -1, -1)]
    assert effective_sample_size(persistent) < effective_sample_size(independent)
    assert effective_sample_size([]) == 0.0


def test_an_absent_covariance_carries_its_reason_and_solves_independently():
    """§3-O②: no silent fallback — the absence names itself all the way into the digest."""
    estimate = absent_covariance("unwired")
    assert estimate.source == "absent:unwired"
    result = solve_allocation(
        [_opportunity("a", "BTCUSDT", mu_r=0.5)], estimate, capital_r=1e9
    )
    assert result.weight_for("a") > 0
    assert "absent:unwired" in json.dumps(result.payload())


# ── determinism (the replay identity axis) ──────────────────────────────────────────────


def test_the_result_is_byte_identical_under_reordering():
    """S04 established byte-identity under symbol enumeration order; S07 keeps it on the policy axis."""
    symbols = [f"S{i}USDT" for i in range(5)]
    covariance = _equicorrelated(symbols, 0.7)
    opportunities = [_opportunity(f"k{i}", symbols[i], max_r=1.0 + i) for i in range(5)]
    forward = solve_allocation(opportunities, covariance, capital_r=3.0)
    reverse = solve_allocation(list(reversed(opportunities)), covariance, capital_r=3.0)
    assert json.dumps(forward.payload(), sort_keys=True) == json.dumps(
        reverse.payload(), sort_keys=True
    )
    assert forward.allocation_version == reverse.allocation_version
    assert forward.distribution_digest == reverse.distribution_digest


def test_a_different_book_yields_a_different_allocation_version():
    covariance = absent_covariance("none")
    base = solve_allocation([_opportunity("a", "BTCUSDT")], covariance, capital_r=3.0)
    other = solve_allocation([_opportunity("a", "BTCUSDT")], covariance, capital_r=4.0)
    assert base.allocation_version != other.allocation_version


def test_duplicate_keys_are_refused_rather_than_silently_collapsed():
    with pytest.raises(ValueError):
        solve_allocation(
            [_opportunity("a", "BTCUSDT"), _opportunity("a", "ETHUSDT")],
            absent_covariance("none"),
            capital_r=1.0,
        )


# ── R4 §2-c item 5: bias / RS as a conditional mu input ─────────────────────────────────


def test_the_bias_constants_agree_with_the_producer():
    """06 restates 01's bias strings rather than importing them — so the two must be asserted equal."""
    assert (BIAS_UP, BIAS_DOWN, BIAS_NEUTRAL) == (
        OBSERVE_BIAS_UP,
        OBSERVE_BIAS_DOWN,
        OBSERVE_BIAS_NEUTRAL,
    )


def test_the_tilt_is_zero_until_its_coefficient_is_measured():
    """0-A: the SCALE of the bias/RS effect is unmeasured, so it contributes nothing yet.

    The orientation score is fully measured (a rank and a sign); what no study in this repo has
    produced is how much expected R a rank-1 reading is worth. Zero is the honest estimate of an
    unmeasured effect — and it is strictly more information-preserving than the retired rule, which
    applied an unmeasured coefficient of infinity.
    """
    assert JointAllocationPolicy().conditional_tilt_r == 0.0
    assert conditional_mu_adjustment(
        symbol="ETHUSDT", side="long", btc_bias=BIAS_UP, anchor_symbol="BTCUSDT",
        rs_rank={"ETHUSDT": 1, "XRPUSDT": 2}, tilt_r=0.0,
    ) == 0.0


def test_the_tilt_orients_by_rank_and_side_when_a_coefficient_is_supplied():
    ranks = {"ETHUSDT": 1, "SOLUSDT": 2, "XRPUSDT": 3}
    kwargs = dict(anchor_symbol="BTCUSDT", btc_bias=BIAS_UP, rs_rank=ranks, tilt_r=0.10)
    strongest_long = conditional_mu_adjustment(symbol="ETHUSDT", side="long", **kwargs)
    middle_long = conditional_mu_adjustment(symbol="SOLUSDT", side="long", **kwargs)
    weakest_long = conditional_mu_adjustment(symbol="XRPUSDT", side="long", **kwargs)
    weakest_short = conditional_mu_adjustment(symbol="XRPUSDT", side="short", **kwargs)

    assert strongest_long == pytest.approx(0.10)
    assert middle_long == pytest.approx(0.0)
    assert weakest_long == pytest.approx(-0.10)
    # The two cases the retired rule admitted are now the TOP of a continuum, not the whole of it.
    assert weakest_short == pytest.approx(0.10)
    # An unranked symbol gets no tilt — never a penalty.
    assert conditional_mu_adjustment(symbol="DOGEUSDT", side="long", **kwargs) == 0.0


def test_the_anchors_own_tilt_follows_the_bias_and_neutral_means_nothing():
    for bias, expected in ((BIAS_UP, 0.10), (BIAS_DOWN, -0.10), (BIAS_NEUTRAL, 0.0)):
        assert conditional_mu_adjustment(
            symbol="BTCUSDT", side="long", btc_bias=bias, anchor_symbol="BTCUSDT",
            rs_rank={"ETHUSDT": 1}, tilt_r=0.10,
        ) == pytest.approx(expected)


def test_a_supplied_tilt_actually_moves_the_allocation():
    """The mechanism must be live, not merely present — a wired-but-inert tilt is a lie."""
    symbols = ("BTCUSDT", "ETHUSDT")
    covariance = _equicorrelated(symbols, 0.3)
    conditional = ConditionalInputs(
        anchor_symbol="BTCUSDT", btc_bias=BIAS_UP,
        # TWO ranked peers: a single peer is simultaneously strongest and weakest, so it carries no
        # ordering information and correctly receives no tilt.
        rs_rank={"ETHUSDT": 1, "XRPUSDT": 2}, active=True,
    )
    opportunities = [_opportunity("eth", "ETHUSDT", mu_r=0.02)]
    flat = JointAllocationPolicy().allocate(
        opportunities, covariance, capital_r=1e9, conditional=conditional
    )
    tilted = JointAllocationPolicy(conditional_tilt_r=0.05).allocate(
        opportunities, covariance, capital_r=1e9, conditional=conditional
    )
    assert tilted.weight_for("eth") > flat.weight_for("eth")


def test_inactive_readings_drop_the_tilt_entirely():
    covariance = _equicorrelated(("ETHUSDT",), 1.0)
    opportunities = [_opportunity("eth", "ETHUSDT", mu_r=0.02)]
    policy = JointAllocationPolicy(conditional_tilt_r=0.05)
    inactive = policy.allocate(
        opportunities, covariance, capital_r=1e9,
        conditional=ConditionalInputs(
            anchor_symbol="BTCUSDT", btc_bias=BIAS_UP,
            rs_rank={"ETHUSDT": 1, "XRPUSDT": 2}, active=False,
        ),
    )
    none_at_all = JointAllocationPolicy().allocate(
        opportunities, covariance, capital_r=1e9
    )
    assert inactive.weight_for("eth") == pytest.approx(none_at_all.weight_for("eth"))


# ── the comparison baseline (replay policy A) ───────────────────────────────────────────


def test_the_legacy_policy_reproduces_the_retired_three_symbol_membership():
    policy = LegacyMembershipPolicy()
    conditional = ConditionalInputs(
        anchor_symbol="BTCUSDT", btc_bias=BIAS_UP,
        rs_rank={"ETHUSDT": 1, "SOLUSDT": 2, "XRPUSDT": 3}, active=True,
    )
    result = policy.allocate(
        [
            _opportunity("BTCUSDT", "BTCUSDT", max_r=1.0),
            _opportunity("ETHUSDT", "ETHUSDT", max_r=1.0),
            _opportunity("XRPUSDT", "XRPUSDT", max_r=1.0),
        ],
        absent_covariance("none"),
        capital_r=99.0,
        conditional=conditional,
    )
    # up bias -> the anchor plus the STRONGEST peer, longs only.
    assert set(result.weights) == {"BTCUSDT", "ETHUSDT"}
    assert result.refusals == {"XRPUSDT": "market_view:not_selected"}


def test_the_legacy_policy_reproduces_the_retired_two_r_side_ceiling():
    policy = LegacyMembershipPolicy()
    conditional = ConditionalInputs(active=False)  # selection released; only the budget applies
    result = policy.allocate(
        [
            AllocationOpportunity(
                key="book", symbol="BTCUSDT", side="long", mu_r=0.0, max_r=0.0,
                setup_id="book", fixed_r=1.9,
            ),
            _opportunity("cand", "ETHUSDT", max_r=0.2),
        ],
        absent_covariance("none"),
        capital_r=99.0,
        conditional=conditional,
    )
    assert result.refusals == {"cand": "market_view:exposure_budget"}


def test_the_legacy_policy_releases_selection_when_the_readings_are_inactive():
    """The retired rule's own fail-open direction, preserved so the baseline is faithful."""
    result = LegacyMembershipPolicy().allocate(
        [_opportunity("XRPUSDT", "XRPUSDT", max_r=1.0)],
        absent_covariance("none"),
        capital_r=99.0,
        conditional=ConditionalInputs(active=False),
    )
    assert result.weight_for("XRPUSDT") == pytest.approx(1.0)


def test_the_two_policies_have_different_identities():
    """A/B is only a comparison if the two runs cannot collide in run identity."""
    assert LegacyMembershipPolicy().policy_id != JointAllocationPolicy().policy_id


# ── the approval binding (R4 §2-c) ──────────────────────────────────────────────────────


def test_a_binding_matches_only_an_identical_one_and_never_an_absent_one():
    binding = AllocationBinding("v1", "d1")
    assert binding.matches(AllocationBinding("v1", "d1"))
    assert not binding.matches(AllocationBinding("v2", "d1"))
    assert not binding.matches(None)  # unknown is not agreement
    assert binding.recorded
    assert not AllocationBinding("", "").recorded


def test_the_holder_publishes_the_latest_binding_and_refuses_a_foreign_type():
    holder = AllocationBindingHolder()
    assert holder.latest() is None
    result = solve_allocation(
        [_opportunity("a", "BTCUSDT")], absent_covariance("none"), capital_r=1.0
    )
    holder.publish(binding_of(result))
    assert holder.latest().allocation_version == result.allocation_version
    with pytest.raises(TypeError):
        holder.publish("not a binding")
