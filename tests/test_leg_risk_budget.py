"""IMP-284 MVP② — 레그 합산 risk 사전배분 SSOT 테스트."""
from __future__ import annotations

import pytest

from engine.execute.execution.leg_risk_budget import allocate_leg_risk


def test_single_leg_parity_with_position_size():
    # 단발 = executor _position_size: qty = (equity*risk%*mult)/|entry-sl|
    p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=1.0,
                          structural_sl=99.0, side="long", leg_entries=[100.0])
    assert p.valid
    budget = 10000.0 * 0.01 * 1.0  # 100
    assert p.budget == pytest.approx(budget)
    # risk_dist=1.0 → qty=100
    assert p.legs[0].qty == pytest.approx(budget / 1.0)
    assert p.total_risk == pytest.approx(budget)


def test_two_leg_equal_weight_sums_to_budget():
    # 핵심 불변식: 풀체결 총 risk == budget (S1 차단조건)
    p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=1.0,
                          structural_sl=98.0, side="long",
                          leg_entries=[100.0, 99.5])  # leg2 더 깊은 진입
    assert p.valid and len(p.legs) == 2
    assert p.total_risk == pytest.approx(p.budget)  # = 100
    # leg 별 risk = budget/2 (균등)
    assert p.legs[0].risk == pytest.approx(50.0)
    assert p.legs[1].risk == pytest.approx(50.0)
    # 깊은 진입(leg2, risk_dist 작음=99.5-98=1.5 vs leg1 2.0)은 qty 더 큼
    assert p.legs[1].qty > p.legs[0].qty


def test_uneven_weight_normalized():
    p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=1.0,
                          structural_sl=98.0, side="long",
                          leg_entries=[100.0, 99.0], leg_weights=[3, 1])  # 0.75/0.25
    assert p.valid
    assert p.legs[0].risk == pytest.approx(75.0)
    assert p.legs[1].risk == pytest.approx(25.0)
    assert p.total_risk == pytest.approx(100.0)


def test_short_side():
    p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=1.0,
                          structural_sl=101.0, side="short",
                          leg_entries=[100.0, 100.5])
    assert p.valid and p.total_risk == pytest.approx(p.budget)


def test_combined_mult_scales_budget():
    p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=0.5,
                          structural_sl=99.0, side="long", leg_entries=[100.0])
    assert p.budget == pytest.approx(50.0) and p.total_risk == pytest.approx(50.0)


def test_combined_mult_sanitize():
    # NaN/≤0/inf → 1.0 (executor 동일)
    for bad in (0.0, -1.0, float("inf"), float("nan")):
        p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=bad,
                              structural_sl=99.0, side="long", leg_entries=[100.0])
        assert p.budget == pytest.approx(100.0), bad


def test_invalid_sl_wrong_side():
    # 롱인데 sl이 entry 위 → invalid
    p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=1.0,
                          structural_sl=101.0, side="long", leg_entries=[100.0])
    assert not p.valid and p.reason == "sl_not_below_entry"


def test_invalid_inputs():
    assert not allocate_leg_risk(equity=0, risk_pct=0.01, combined_mult=1.0,
                                 structural_sl=99.0, side="long", leg_entries=[100.0]).valid
    assert not allocate_leg_risk(equity=1000, risk_pct=0.01, combined_mult=1.0,
                                 structural_sl=99.0, side="long", leg_entries=[]).valid
    assert not allocate_leg_risk(equity=1000, risk_pct=0.01, combined_mult=1.0,
                                 structural_sl=99.0, side="xxx", leg_entries=[100.0]).valid
