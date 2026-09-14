"""``learn/cross_symbol_predictive`` 계약 — 두 가설의 채점기 (S10).

세 개의 합성 검정이 이 파일의 뼈대다(S10 A+ 기준 2·3):

* (a) 알트 = β·BTC + 독립잡음(**진짜 lead-lag 0**)인데 앵커가 자기상관을 가지면, 원계열의
  지연 상관은 유의하다. 공통 beta 를 제거하면 그 유의성이 사라져야 한다.
* (b) 인위적으로 k 지연을 심은 패널에서 격자가 **그 k 만** 유의하게 낸다(최대치 선택 없이).
* (c) 시각 좌표를 하루 밀면 신호–수익 짝이 깨져 결과가 달라진다(= 정렬이 실제로 쓰인다).
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.paired_block import BLOCK_LENGTH_RULE, default_block_length
from auto_trade.research.learn.cross_symbol_predictive import (
    CrossSection,
    CrossSectionReading,
    CrossSymbolRefused,
    build_cross_sections,
    circular_block_ci,
    cross_sectional_ic,
    excess_forward_return,
    family_alpha,
    lagged_correlation_grid,
    ols_slope,
    pearson,
    pooled_signal_slope,
    residualize_common_beta,
    spearman,
    step_returns,
    synchronized_step_returns,
)

HOUR = timedelta(hours=1)
START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _ar1(count: int, *, phi: float, seed: int) -> list:
    rng = random.Random(seed)
    values = [0.0]
    for _ in range(count - 1):
        values.append(phi * values[-1] + rng.gauss(0.0, 1.0))
    return values


# ── (a) 공통 beta 제거 ───────────────────────────────────────────────────────────────────


def test_common_beta_removal_kills_inherited_lag_correlation():
    """β·BTC + 독립잡음: 제거 전 k=1 유의, 제거 후 CI 가 0 을 품는다 (진짜 lead-lag 0)."""
    anchor = _ar1(600, phi=0.6, seed=11)
    rng = random.Random(12)
    # 알트는 **동시점** 앵커에만 반응한다 — 어떤 지연 항도 없다.
    target = [1.0 * value + rng.gauss(0.0, 0.5) for value in anchor]

    raw = lagged_correlation_grid(
        anchor, target, lags=[1], seed=101, resamples=800, minimum_samples=30
    )
    assert raw[0].interval.point is not None and raw[0].interval.point > 0.3
    assert raw[0].interval.positive_lower_bound, raw[0].as_document()

    fit = residualize_common_beta(anchor, target)
    assert fit is not None
    assert fit.beta == pytest.approx(1.0, abs=0.1)
    cleaned = lagged_correlation_grid(
        anchor, fit.residuals, lags=[1], seed=101, resamples=800, minimum_samples=30
    )
    interval = cleaned[0].interval
    assert not interval.degenerate
    assert interval.lower is not None and interval.upper is not None
    assert interval.lower < 0.0 < interval.upper, interval.as_document()


def test_contemporaneous_cell_of_a_residual_is_zero_by_construction():
    """k=0 칸이 0 이라는 것이 '제거가 실제로 일어났다'의 확인이다."""
    anchor = _ar1(300, phi=0.4, seed=21)
    rng = random.Random(22)
    target = [0.8 * value + rng.gauss(0.0, 0.4) for value in anchor]
    fit = residualize_common_beta(anchor, target)
    assert fit is not None
    assert pearson(anchor, fit.residuals) == pytest.approx(0.0, abs=1e-12)


# ── (b) 심은 지연의 회수 ────────────────────────────────────────────────────────────────


def test_planted_lag_is_recovered_and_the_whole_grid_is_reported():
    """k=3 만 유의하고, 나머지 칸도 **전부** 결과에 실린다(최대치 선택 없음)."""
    planted = 3
    rng = random.Random(31)
    anchor = [rng.gauss(0.0, 1.0) for _ in range(700)]
    noise = random.Random(32)
    target = [
        (0.9 * anchor[position - planted] if position >= planted else 0.0)
        + noise.gauss(0.0, 0.4)
        for position in range(len(anchor))
    ]
    fit = residualize_common_beta(anchor, target)
    assert fit is not None
    assert abs(fit.beta) < 0.2  # 동시점 성분은 없다

    lags = [0, 1, 2, 3, 4, 5, 6]
    corrected = family_alpha(0.0125, len(lags))
    grid = lagged_correlation_grid(
        anchor,
        fit.residuals,
        lags=lags,
        alpha=corrected,
        seed=303,
        resamples=800,
        minimum_samples=30,
    )
    assert [reading.lag for reading in grid] == lags  # 격자 전량

    significant = [reading.lag for reading in grid if reading.interval.excludes_zero]
    assert significant == [planted], [reading.as_document() for reading in grid]
    assert grid[planted].interval.point is not None
    assert grid[planted].interval.point > 0.5


def test_lag_grid_refuses_negative_lags_and_length_mismatch():
    with pytest.raises(CrossSymbolRefused):
        lagged_correlation_grid([1.0, 2.0], [1.0, 2.0], lags=[-1], seed=1)
    with pytest.raises(CrossSymbolRefused):
        lagged_correlation_grid([1.0, 2.0], [1.0], lags=[0], seed=1)
    with pytest.raises(CrossSymbolRefused):
        lagged_correlation_grid([1.0, 2.0], [1.0, 2.0], lags=[], seed=1)


def test_lag_cell_without_enough_samples_is_absent_not_guessed():
    grid = lagged_correlation_grid(
        [1.0, 2.0, 3.0, 4.0], [1.0, 3.0, 2.0, 5.0], lags=[0, 1], seed=7, minimum_samples=30
    )
    for reading in grid:
        assert reading.interval.point is None
        assert reading.interval.degenerate


# ── (c) lookahead 뮤테이션 ──────────────────────────────────────────────────────────────


def _planted_panel(*, bars: int, seed: int):
    """다음 1 시간의 초과수익 순서를 t 시점 신호가 결정하는 합성 패널."""
    rng = random.Random(seed)
    symbols = ("ALTA", "ALTB", "ALTC")
    closes = {name: {} for name in ("BTCUSDT",) + symbols}
    prices = {name: 100.0 for name in closes}
    signals = {}
    coordinate = START
    for _ in range(bars):
        for name in closes:
            closes[name][coordinate] = prices[name]
        ordering = list(symbols)
        rng.shuffle(ordering)
        # 강한 신호: +1 / 0 / -1 이 다음 한 시간의 초과수익 순서를 그대로 만든다.
        section = {}
        anchor_move = rng.gauss(0.0, 0.002)
        prices["BTCUSDT"] *= 1.0 + anchor_move
        for position, name in enumerate(ordering):
            score = 1.0 - position
            section[name] = score
            # 잡음이 가끔 순서를 뒤집는다 — 완벽한 순서는 재표본 분포를 한 점으로 만들고,
            # 그 점은 신뢰구간이 아니라 퇴화 표본이다(모듈의 degenerate 판정).
            prices[name] *= 1.0 + anchor_move + score * 0.004 + rng.gauss(0.0, 0.003)
        signals[coordinate] = section
        coordinate = coordinate + HOUR
    for name in closes:
        closes[name][coordinate] = prices[name]
    return signals, closes


def test_shifting_the_price_clock_by_one_day_destroys_the_measured_ic():
    """정렬이 실제로 쓰인다 — 가격 좌표를 하루 밀면 같은 신호가 아무것도 못 맞힌다."""
    signals, closes = _planted_panel(bars=400, seed=41)
    sections = build_cross_sections(
        signals, closes, anchor_symbol="BTCUSDT", horizon=HOUR
    )
    assert len(sections) >= 300
    honest = cross_sectional_ic(sections, seed=404, resamples=600)
    assert honest.point is not None and honest.point > 0.5
    assert honest.positive_lower_bound, honest.as_document()

    shifted_closes = {
        symbol: {
            coordinate + timedelta(days=1): price for coordinate, price in series.items()
        }
        for symbol, series in closes.items()
    }
    mutated_sections = build_cross_sections(
        signals, shifted_closes, anchor_symbol="BTCUSDT", horizon=HOUR
    )
    mutated = cross_sectional_ic(mutated_sections, seed=404, resamples=600)
    # 하루 밀린 시계에서는 겹치는 구간이 남더라도 그 짝은 다른 시장시간의 수익이다.
    assert mutated.point != honest.point
    assert not mutated.positive_lower_bound, mutated.as_document()


def test_excess_forward_return_reads_exactly_two_coordinates():
    anchor = {START: 100.0, START + HOUR: 101.0}
    closes = {START: 50.0, START + HOUR: 51.0}
    value = excess_forward_return(closes, anchor, START, horizon=HOUR)
    assert value == pytest.approx(51.0 / 50.0 - 1.0 - (101.0 / 100.0 - 1.0))
    # 끝 좌표가 없으면 가장 가까운 봉으로 대체하지 않는다.
    assert excess_forward_return({START: 50.0}, anchor, START, horizon=HOUR) is None
    # 앵커 쪽이 비어도 마찬가지.
    assert excess_forward_return(closes, {START: 100.0}, START, horizon=HOUR) is None
    with pytest.raises(CrossSymbolRefused):
        excess_forward_return(closes, anchor, START, horizon=timedelta(0))


def test_build_cross_sections_excludes_the_anchor_and_thin_sections():
    signals = {START: {"BTCUSDT": 1.0, "ALTA": 1.0, "ALTB": -1.0}}
    closes = {
        "BTCUSDT": {START: 100.0, START + HOUR: 100.0},
        "ALTA": {START: 10.0, START + HOUR: 11.0},
        "ALTB": {START: 10.0, START + HOUR: 9.0},
    }
    sections = build_cross_sections(
        signals, closes, anchor_symbol="BTCUSDT", horizon=HOUR
    )
    assert len(sections) == 1
    assert [reading.symbol for reading in sections[0].readings] == ["ALTA", "ALTB"]

    thin = build_cross_sections(
        {START: {"BTCUSDT": 1.0, "ALTA": 1.0}},
        closes,
        anchor_symbol="BTCUSDT",
        horizon=HOUR,
    )
    assert thin == ()


# ── 공통 패널 · 스텝 계약 ───────────────────────────────────────────────────────────────


def test_step_returns_drops_a_step_that_crossed_a_missed_bar():
    series = [
        (START, 100.0),
        (START + HOUR, 101.0),
        (START + 3 * HOUR, 102.0),  # 한 봉 결측 -> 이 스텝은 두 케이던스를 지났다
        (START + 4 * HOUR, 103.0),
    ]
    returns = step_returns(series, step=HOUR)
    assert [coordinate for coordinate, _ in returns] == [
        START + HOUR,
        START + 4 * HOUR,
    ]
    with pytest.raises(CrossSymbolRefused):
        step_returns(series, step=timedelta(0))


def test_synchronized_step_returns_keeps_only_common_coordinates():
    closes = {
        "BTCUSDT": [
            (START, 100.0),
            (START + HOUR, 101.0),
            (START + 2 * HOUR, 102.0),
        ],
        "ALTA": [
            (START, 10.0),
            (START + HOUR, 10.5),
        ],
    }
    coordinates, rows = synchronized_step_returns(
        closes, symbols=["BTCUSDT", "ALTA"], step=HOUR
    )
    assert coordinates == (START + HOUR,)
    assert rows[0][0] == pytest.approx(0.01)
    assert rows[0][1] == pytest.approx(0.05)


# ── 부트스트랩·통계량 계약 ──────────────────────────────────────────────────────────────


def test_circular_block_ci_is_deterministic_and_quotes_the_shared_rule():
    rng = random.Random(51)
    units = [(rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0)) for _ in range(200)]
    statistic = lambda sample: pearson(
        [pair[0] for pair in sample], [pair[1] for pair in sample]
    )
    scalars = [pair[1] for pair in units]
    first = circular_block_ci(units, statistic, scalars=scalars, seed=9, resamples=300)
    second = circular_block_ci(units, statistic, scalars=scalars, seed=9, resamples=300)
    assert first == second
    assert first.block_length == default_block_length(len(units))
    assert first.block_length_rule == BLOCK_LENGTH_RULE
    assert first.resamples_used > 0
    assert 0.0 < first.n_eff <= len(units)


def test_circular_block_ci_refuses_broken_contracts():
    units = [(1.0, 2.0), (2.0, 1.0), (3.0, 4.0)]
    statistic = lambda sample: 1.0
    with pytest.raises(CrossSymbolRefused):
        circular_block_ci(units, statistic, scalars=[1.0], seed=1)
    with pytest.raises(CrossSymbolRefused):
        circular_block_ci(units, statistic, scalars=[1.0, 2.0, 3.0], seed=True)
    with pytest.raises(CrossSymbolRefused):
        circular_block_ci(units, statistic, scalars=[1.0, 2.0, 3.0], seed=1, alpha=0.9)


def test_a_constant_resample_distribution_is_degenerate_not_significant():
    units = [(float(index), 1.0) for index in range(30)]
    interval = circular_block_ci(
        units, lambda sample: 1.0, scalars=[1.0] * 30, seed=3, resamples=50
    )
    assert interval.degenerate
    assert not interval.positive_lower_bound
    assert not interval.excludes_zero


def test_empty_sections_yield_an_absent_interval():
    interval = cross_sectional_ic([], seed=1, resamples=10)
    assert interval.point is None and interval.degenerate
    assert interval.n == 0


def test_pooled_slope_reads_forward_per_signal_unit():
    sections = tuple(
        CrossSection(
            coordinate=START + index * HOUR,
            readings=(
                CrossSectionReading(symbol="ALTA", signal=1.0, forward=0.02),
                CrossSectionReading(symbol="ALTB", signal=-1.0, forward=-0.02),
            ),
        )
        for index in range(40)
    )
    interval = pooled_signal_slope(sections, seed=5, resamples=200)
    assert interval.point == pytest.approx(0.02)


def test_spearman_uses_midranks_for_ties():
    assert spearman([1.0, 1.0, 2.0], [1.0, 1.0, 2.0]) == pytest.approx(1.0)
    assert spearman([1.0, 2.0, 3.0], [3.0, 2.0, 1.0]) == pytest.approx(-1.0)
    assert spearman([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]) is None
    assert spearman([1.0], [1.0]) is None


def test_pearson_and_slope_abstain_on_degenerate_input():
    assert pearson([1.0, 1.0], [1.0, 2.0]) is None
    assert ols_slope([1.0, 1.0], [1.0, 2.0]) is None
    assert ols_slope([0.0, 1.0], [1.0, 3.0]) == pytest.approx(2.0)


def test_family_alpha_is_bonferroni_and_validated():
    assert family_alpha(0.0125, 4) == pytest.approx(0.003125)
    with pytest.raises(CrossSymbolRefused):
        family_alpha(0.0125, 0)
    with pytest.raises(CrossSymbolRefused):
        family_alpha(0.6, 3)


def test_residualize_refuses_mismatched_windows_and_abstains_on_short_ones():
    with pytest.raises(CrossSymbolRefused):
        residualize_common_beta([1.0, 2.0], [1.0])
    assert residualize_common_beta([1.0, 2.0], [1.0, 2.0]) is None
    assert residualize_common_beta([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]) is None


def test_cross_section_coordinate_must_be_timezone_aware():
    with pytest.raises(CrossSymbolRefused):
        CrossSection(
            coordinate=datetime(2024, 1, 1),
            readings=(CrossSectionReading(symbol="ALTA", signal=1.0, forward=0.0),),
        )


def test_interval_document_carries_every_judging_coordinate():
    rng = random.Random(61)
    units = [(rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0)) for _ in range(60)]
    interval = circular_block_ci(
        units,
        lambda sample: pearson([p[0] for p in sample], [p[1] for p in sample]),
        scalars=[pair[1] for pair in units],
        seed=13,
        resamples=100,
    )
    document = interval.as_document()
    for field in (
        "point",
        "lower",
        "upper",
        "n",
        "n_eff",
        "block_length",
        "block_length_rule",
        "resamples",
        "resamples_used",
        "seed",
        "alpha",
        "degenerate",
    ):
        assert field in document
    assert math.isfinite(document["n_eff"])


# ── 빠른 경로 == 일반 엔진 (근사가 아니라 등가) ─────────────────────────────────────────


def _pair_units(pairs):
    from auto_trade.research.learn.cross_symbol_predictive import MomentUnit

    return [
        MomentUnit(count=1.0, sum_x=x, sum_y=y, sum_xx=x * x, sum_yy=y * y, sum_xy=x * y)
        for x, y in pairs
    ]


@pytest.mark.parametrize("statistic", ["correlation", "slope"])
def test_moment_fast_path_reproduces_the_general_engine(statistic):
    """같은 seed·같은 블록·같은 잘림 -> 같은 수(부동소수 합산 순서만 다르다)."""
    from auto_trade.research.learn.cross_symbol_predictive import moment_block_ci

    rng = random.Random(71)
    pairs = [(rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0)) for _ in range(137)]
    if statistic == "correlation":
        reference_statistic = lambda sample: pearson(
            [pair[0] for pair in sample], [pair[1] for pair in sample]
        )
    else:
        reference_statistic = lambda sample: ols_slope(
            [pair[0] for pair in sample], [pair[1] for pair in sample]
        )
    reference = circular_block_ci(
        pairs,
        reference_statistic,
        scalars=[pair[1] for pair in pairs],
        seed=17,
        resamples=250,
    )
    fast = moment_block_ci(
        _pair_units(pairs), statistic=statistic, seed=17, resamples=250
    )
    assert fast.n == reference.n
    assert fast.block_length == reference.block_length
    assert fast.resamples_used == reference.resamples_used
    assert fast.point == pytest.approx(reference.point, abs=1e-9)
    assert fast.lower == pytest.approx(reference.lower, abs=1e-9)
    assert fast.upper == pytest.approx(reference.upper, abs=1e-9)
    assert fast.n_eff == pytest.approx(reference.n_eff, abs=1e-9)


def test_moment_mean_path_reproduces_the_general_engine():
    from auto_trade.research.learn.cross_symbol_predictive import MomentUnit, moment_block_ci

    rng = random.Random(73)
    values = [rng.gauss(0.5, 1.0) for _ in range(91)]
    reference = circular_block_ci(
        values,
        lambda sample: sum(sample) / len(sample),
        scalars=values,
        seed=23,
        resamples=200,
    )
    fast = moment_block_ci(
        [
            MomentUnit(
                count=1.0, sum_x=0.0, sum_y=value, sum_xx=0.0, sum_yy=value * value, sum_xy=0.0
            )
            for value in values
        ],
        statistic="mean_y",
        seed=23,
        resamples=200,
    )
    assert fast.point == pytest.approx(reference.point, abs=1e-9)
    assert fast.lower == pytest.approx(reference.lower, abs=1e-9)
    assert fast.upper == pytest.approx(reference.upper, abs=1e-9)


def test_moment_block_ci_refuses_unknown_statistics_and_bad_seeds():
    from auto_trade.research.learn.cross_symbol_predictive import moment_block_ci

    units = _pair_units([(1.0, 2.0), (2.0, 1.0), (3.0, 5.0)])
    with pytest.raises(CrossSymbolRefused):
        moment_block_ci(units, statistic="sharpe", seed=1)
    with pytest.raises(CrossSymbolRefused):
        moment_block_ci(units, statistic="correlation", seed=True)
    with pytest.raises(CrossSymbolRefused):
        moment_block_ci(units, statistic="correlation", seed=1, resamples=0)


def test_moment_unit_refuses_unpaired_sequences():
    from auto_trade.research.learn.cross_symbol_predictive import moment_unit

    with pytest.raises(CrossSymbolRefused):
        moment_unit([1.0, 2.0], [1.0])


def test_build_cross_sections_without_an_anchor_series_is_empty():
    sections = build_cross_sections(
        {START: {"ALTA": 1.0, "ALTB": -1.0}},
        {"ALTA": {START: 10.0, START + HOUR: 11.0}},
        anchor_symbol="BTCUSDT",
        horizon=HOUR,
    )
    assert sections == ()


def test_moment_block_ci_on_no_units_is_absent():
    from auto_trade.research.learn.cross_symbol_predictive import moment_block_ci

    interval = moment_block_ci([], statistic="correlation", seed=1, resamples=10)
    assert interval.n == 0
    assert interval.point is None
    assert interval.degenerate


def test_synchronized_step_returns_rejects_a_duplicated_coordinate():
    closes = {
        "BTCUSDT": [(START, 100.0), (START + HOUR, 101.0), (START + HOUR, 101.5)],
        "ALTA": [(START, 10.0), (START + HOUR, 10.5)],
    }
    with pytest.raises(ValueError):
        synchronized_step_returns(closes, symbols=["BTCUSDT", "ALTA"], step=HOUR)


def test_missing_hour_cannot_be_compressed_into_a_one_hour_lag():
    closes = {
        symbol: [(START + index * HOUR, 100.0 + index * index) for index in (0, 1, 2, 4, 5, 6)]
        for symbol in ("BTCUSDT", "ALTA")
    }
    coordinates, rows = synchronized_step_returns(closes, symbols=list(closes), step=HOUR)
    assert coordinates[2] - coordinates[1] == 3 * HOUR
    with pytest.raises(CrossSymbolRefused, match="irregular panel"):
        lagged_correlation_grid(
            [row[0] for row in rows], [row[1] for row in rows], lags=[1], seed=1,
            coordinates=coordinates, step=HOUR, minimum_samples=2, resamples=10,
        )


@pytest.mark.parametrize("bad", ["missing_step", "missing_coordinates", "length", "duplicate", "naive"])
def test_timestamp_contract_cannot_be_partially_supplied(bad):
    coordinates = [START + index * HOUR for index in range(3)]
    kwargs = {"coordinates": coordinates, "step": HOUR}
    if bad == "missing_step":
        del kwargs["step"]
    elif bad == "missing_coordinates":
        del kwargs["coordinates"]
    elif bad == "length":
        coordinates.pop()
    elif bad == "duplicate":
        coordinates[1] = coordinates[0]
    else:
        coordinates[0] = START.replace(tzinfo=None)
    with pytest.raises(CrossSymbolRefused):
        lagged_correlation_grid([1, 2, 3], [2, 1, 4], lags=[1], seed=1, **kwargs)


def test_bilateral_family_alpha_spends_only_the_total_budget():
    tail = family_alpha(0.0125, 48, tails=2)
    assert tail == pytest.approx(0.00013020833333333333)
    assert 2 * 48 * tail == pytest.approx(0.0125)
    for tails in (0, 3, True):
        with pytest.raises(CrossSymbolRefused):
            family_alpha(0.0125, 48, tails=tails)


@pytest.mark.parametrize("estimator", [cross_sectional_ic, pooled_signal_slope])
def test_two_cross_sections_do_not_resolve_a_sign(estimator):
    from auto_trade.research.learn.paired_block import minimum_sign_resolution_days

    sections = tuple(
        CrossSection(START + index * HOUR, tuple(
            CrossSectionReading(symbol, signal, forward)
            for symbol, signal, forward in zip(("A", "B", "C"), (1, 0, -1), forwards)
        ))
        for index, forwards in enumerate(((3, 2, 1), (2, 3, 1)))
    )
    interval = estimator(sections, seed=1, resamples=100)
    assert interval.point == pytest.approx(0.75)
    assert interval.minimum_independent_observations == minimum_sign_resolution_days(interval.alpha)
    assert interval.block_count == 2
    assert not interval.resolution_sufficient
    assert not interval.positive_lower_bound and not interval.excludes_zero
    assert interval.lower is None and interval.resamples_used == 0


@pytest.mark.parametrize("engine", ["general", "moment"])
@pytest.mark.parametrize("alpha", [0.0125, family_alpha(0.0125, 48, tails=2)])
def test_resolution_requires_full_independent_blocks_and_effective_n(engine, alpha):
    from auto_trade.research.learn.cross_symbol_predictive import moment_block_ci, moment_unit
    from auto_trade.research.learn.paired_block import minimum_sign_resolution_days

    floor = minimum_sign_resolution_days(alpha)
    # 2*floor-1 observations contain only floor-1 complete length-2 blocks.
    values = [1.0 + index % 2 for index in range(2 * floor - 1)]
    if engine == "general":
        interval = circular_block_ci(values, lambda sample: sum(sample) / len(sample),
                                     scalars=values, seed=1, alpha=alpha, block_length=2, resamples=20)
    else:
        interval = moment_block_ci([moment_unit([0], [value]) for value in values],
                                   statistic="mean_y", seed=1, alpha=alpha, block_length=2, resamples=20)
    assert interval.n > floor
    assert interval.block_count == floor - 1
    assert interval.n_eff <= floor - 1
    assert not interval.resolution_sufficient
    assert not interval.positive_lower_bound


def test_serial_dependence_can_fail_resolution_despite_enough_blocks():
    values = [float(index) for index in range(100)]
    interval = circular_block_ci(values, lambda sample: sum(sample) / len(sample),
                                 scalars=values, seed=1, resamples=20)
    assert interval.block_count >= interval.minimum_independent_observations
    assert interval.n_eff < interval.minimum_independent_observations
    assert not interval.positive_lower_bound


@pytest.mark.parametrize("statistic", ["correlation", "slope", "mean_y"])
@pytest.mark.parametrize("block_length", [3, 5, 100])
def test_oversized_block_is_clipped_equally_by_both_engines(statistic, block_length):
    from auto_trade.research.learn.cross_symbol_predictive import moment_block_ci

    pairs = [(1.0, 2.0), (2.0, 1.0), (3.0, 5.0)]
    functions = {
        "correlation": lambda sample: pearson([x for x, _ in sample], [y for _, y in sample]),
        "slope": lambda sample: ols_slope([x for x, _ in sample], [y for _, y in sample]),
        "mean_y": lambda sample: sum(y for _, y in sample) / len(sample),
    }
    reference = circular_block_ci(pairs, functions[statistic], scalars=[y for _, y in pairs],
                                  seed=1, resamples=20, block_length=block_length)
    fast = moment_block_ci(_pair_units(pairs), statistic=statistic, seed=1,
                           resamples=20, block_length=block_length)
    assert fast.block_length == reference.block_length == 3
    assert fast.point == pytest.approx(reference.point)
    assert fast.lower == reference.lower is None
    assert fast.degenerate and reference.degenerate
    assert fast.n_eff == reference.n_eff == 1


@pytest.mark.parametrize("statistic", ["correlation", "slope", "mean_y"])
@pytest.mark.parametrize("pairs", [[(0.1, 0.2)] * 91, [(float(i), 0.1) for i in range(91)]])
def test_exact_decimal_degeneracy_is_not_significance(statistic, pairs):
    from auto_trade.research.learn.cross_symbol_predictive import moment_block_ci

    interval = moment_block_ci(_pair_units(pairs), statistic=statistic, seed=23, resamples=100)
    assert interval.degenerate
    assert not interval.positive_lower_bound and not interval.excludes_zero
    if statistic == "correlation" or (statistic == "slope" and len(set(x for x, _ in pairs)) == 1):
        assert interval.point is None


def test_identical_decimal_slopes_do_not_gain_variance_from_summation_order():
    from auto_trade.research.learn.cross_symbol_predictive import moment_block_ci

    pairs = [(float(index), 0.1 * index + 0.2) for index in range(91)]
    # Permuting time removes a trend-induced n_eff refusal: the test reaches resampling.
    random.Random(10).shuffle(pairs)
    fast = moment_block_ci(_pair_units(pairs), statistic="slope", seed=23, resamples=100)
    assert fast.resamples_used == 100
    assert fast.point == pytest.approx(0.1)
    assert fast.degenerate
    assert not fast.positive_lower_bound
    assert pearson([0.1] * 30, [0.2] * 30) is None
    assert ols_slope([0.1] * 30, list(range(30))) is None


def test_step_return_never_labels_a_half_hour_as_an_hour():
    returns = step_returns([(START, 100.0), (START + HOUR / 2, 101.0),
                            (START + HOUR, 102.0), (START + 2 * HOUR, 103.0)], step=HOUR)
    assert returns == ((START + 2 * HOUR, (103.0 - 102.0) / 102.0),)


@pytest.mark.parametrize("estimator", [cross_sectional_ic, pooled_signal_slope])
def test_rs_gapped_sections_cannot_be_block_bootstrapped_as_contiguous(estimator):
    sections = [CrossSection(START + index * HOUR, (
        CrossSectionReading("A", 1.0, 0.01), CrossSectionReading("B", -1.0, -0.01),
    )) for index in (0, 1, 3, 4)]
    with pytest.raises(CrossSymbolRefused, match="irregular panel"):
        estimator(sections, seed=1, resamples=10, step=HOUR)


def test_filtering_an_unrankable_section_does_not_compress_the_ic_clock():
    sections = [CrossSection(START + index * HOUR, (
        CrossSectionReading("A", 1.0, 0.01),
        CrossSectionReading("B", 1.0 if index == 2 else -1.0, -0.01),
    )) for index in range(5)]
    with pytest.raises(CrossSymbolRefused, match="irregular panel"):
        cross_sectional_ic(sections, seed=1, resamples=10, step=HOUR)
