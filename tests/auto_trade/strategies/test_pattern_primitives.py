from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.models import Timeframe
from auto_trade.strategies.pattern_primitives import (
    PatternGeometry,
    PatternLine,
    PatternLineRole,
    PatternPivot,
    PatternPivotKind,
    supertrend_lookback,
    warmed_supertrend,
    warmed_wilder_rsi,
    wilder_rsi,
)


NOW = datetime(2026, 7, 18, 12, tzinfo=timezone.utc)


def test_warmed_rsi_and_supertrend_use_fixed_prefix_independent_windows() -> None:
    values = tuple(100.0 + i + (0.5 if i % 3 == 0 else -0.25) for i in range(120))
    values = values + tuple(100.0 + i for i in range(120, 160))
    assert warmed_wilder_rsi(values[-139:], 14) is None
    assert warmed_wilder_rsi(values, 14) == warmed_wilder_rsi(values[-140:], 14)
    assert supertrend_lookback(10) == 100

    from auto_trade.market_data.models import CandleBar

    bars = tuple(
        CandleBar(
            open_time=NOW + timedelta(minutes=5 * i),
            close_time=NOW + timedelta(minutes=5 * (i + 1)),
            open=values[i], high=values[i] + 1.0, low=values[i] - 1.0,
            close=values[i] + 0.2, volume=10.0,
        )
        for i in range(120)
    )
    assert warmed_supertrend(bars[-99:], 10, 3.0) is None
    assert warmed_supertrend(bars, 10, 3.0) == warmed_supertrend(bars[-100:], 10, 3.0)


def test_flat_window_rsi_abstains_but_a_lossless_climb_still_reads_max() -> None:
    """P9 (2026-09-05): 분산 0(정지 종목·동결 피드)은 판독이 아니라 기권이다.

    구 코드는 ``average_gain == average_loss == 0`` (정의되지 않은 0/0)에 100.0 — 이 조직이
    낼 수 있는 **최대 과매수** — 을 답했고, 소비자 6곳의 ``rsi >= 70`` / ``<= 30`` 분기가 죽은
    테이프 위에서 판정했다. 손실이 진짜 0인 상승 창의 100.0 은 실제 판독이므로 유지한다.
    """
    flat = [100.0] * 140
    assert wilder_rsi(flat, 14) is None
    assert warmed_wilder_rsi([100.0] * 200, 14) is None
    # 단조 상승(손실 0)은 그대로 100.0.
    assert wilder_rsi([100.0 + index for index in range(140)], 14) == 100.0


def test_trigger_exclusion_keeps_prior_organs_causal() -> None:
    values = tuple(100.0 + 0.1 * i + (0.4 if i % 2 else -0.4) for i in range(141))
    changed = values[:-1] + (values[-1] + 20.0,)

    assert warmed_wilder_rsi(values[:-1], 14) == warmed_wilder_rsi(changed[:-1], 14)
    assert warmed_wilder_rsi(values, 14) != warmed_wilder_rsi(changed, 14)


def _pivot(kind: PatternPivotKind, price: float, index: int) -> PatternPivot:
    bar_close = NOW - timedelta(minutes=15 * (8 - index))
    return PatternPivot(
        kind=kind,
        price=price,
        bar_close_time=bar_close,
        confirmed_at=bar_close + timedelta(minutes=30),
        source_index=index,
    )


def _line(role: PatternLineRole, *, slope: float, value: float) -> PatternLine:
    return PatternLine(
        role=role,
        slope_per_bar=slope,
        intercept=value - slope * 8,
        fit_start=NOW - timedelta(hours=3),
        fit_end=NOW - timedelta(minutes=30),
        tolerance_price=0.25,
        value_at_confirmation=value,
    )


def _geometry() -> PatternGeometry:
    upper = _line(PatternLineRole.RESISTANCE, slope=-0.5, value=105.0)
    lower = _line(PatternLineRole.SUPPORT, slope=0.0, value=95.0)
    return PatternGeometry(
        pattern_type="descending_triangle",
        timeframe=Timeframe.M15,
        pivots=(
            _pivot(PatternPivotKind.HIGH, 110.0, 1),
            _pivot(PatternPivotKind.LOW, 95.0, 2),
            _pivot(PatternPivotKind.HIGH, 107.0, 4),
            _pivot(PatternPivotKind.LOW, 95.1, 5),
        ),
        neckline=lower,
        upper_line=upper,
        lower_line=lower,
        apex_index=20.0,
        formation_start=NOW - timedelta(hours=3),
        formation_end=NOW - timedelta(minutes=15),
        break_bar_close_time=NOW,
        atr_at_confirmation=2.0,
        config_fingerprint="pattern-config-v1",
    )


def test_pattern_geometry_is_frozen_typed_and_fingerprint_binds_all_fields() -> None:
    geometry = _geometry()
    assert geometry.neckline.value_at(8) == pytest.approx(95.0)
    assert geometry.fingerprint == _geometry().fingerprint

    mutations = (
        replace(geometry.pivots[0], price=110.1),
        replace(geometry.pivots[0], confirmed_at=geometry.pivots[0].confirmed_at + timedelta(seconds=1)),
    )
    for pivot in mutations:
        changed = replace(geometry, pivots=(pivot,) + geometry.pivots[1:])
        assert changed.fingerprint != geometry.fingerprint
    assert replace(geometry, apex_index=21.0).fingerprint != geometry.fingerprint
    assert replace(geometry, config_fingerprint="pattern-config-v2").fingerprint != geometry.fingerprint


@pytest.mark.parametrize("price", [0.0, -1.0, float("nan"), float("inf")])
def test_pattern_pivot_rejects_nonpositive_or_nonfinite_price(price: float) -> None:
    with pytest.raises(ValueError, match="pivot price"):
        _pivot(PatternPivotKind.HIGH, price, 1)


def test_pattern_primitives_reject_noncausal_times_indices_and_lines() -> None:
    pivot = _pivot(PatternPivotKind.HIGH, 110.0, 1)
    with pytest.raises(ValueError, match="confirmed_at"):
        replace(pivot, confirmed_at=pivot.bar_close_time - timedelta(seconds=1))
    with pytest.raises(ValueError, match="source_index"):
        replace(pivot, source_index=-1)

    line = _line(PatternLineRole.SUPPORT, slope=0.0, value=95.0)
    with pytest.raises(ValueError, match="fit"):
        replace(line, fit_start=line.fit_end + timedelta(seconds=1))
    with pytest.raises(ValueError, match="tolerance"):
        replace(line, tolerance_price=0.0)

    geometry = _geometry()
    with pytest.raises(ValueError, match="break bar"):
        replace(geometry, break_bar_close_time=geometry.formation_end)
    with pytest.raises(ValueError, match="apex"):
        replace(geometry, apex_index=4.0)
    with pytest.raises(ValueError, match="boundary lines"):
        replace(geometry, upper_line=None)


def test_pattern_geometry_rejects_naive_times_and_empty_config_identity() -> None:
    geometry = _geometry()
    with pytest.raises(ValueError, match="timezone-aware"):
        replace(geometry, formation_start=geometry.formation_start.replace(tzinfo=None))
    with pytest.raises(ValueError, match="config_fingerprint"):
        replace(geometry, config_fingerprint=" ")
