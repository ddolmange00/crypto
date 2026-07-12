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
    # NaN/inf(무효 입력) → 1.0 (executor 동일)
    for bad in (float("inf"), float("nan")):
        p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=bad,
                              structural_sl=99.0, side="long", leg_entries=[100.0])
        assert p.budget == pytest.approx(100.0), bad
    # ≤0 = 의도된 no-size(G13 sm≤0→0 qty 와 동일 의미론, quant F5) → budget 0 (구 1.0 승격 = 풀사이즈 역전 위험)
    for zero in (0.0, -1.0):
        p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=zero,
                              structural_sl=99.0, side="long", leg_entries=[100.0])
        assert p.budget == pytest.approx(0.0), zero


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


def test_risk_budget_cap_clamps_boosted_total():
    # W2-S9 S1: 배수>1.0 로 부풀린 총 leg risk 가 per-trade cap 을 넘지 못하게 clamp
    #   (ladder 분할 0.6/0.4 로 각 leg 이 per-order cap 아래로 슬립하던 우회 봉합).
    equity, risk_pct, cap = 10000.0, 0.01, 100.0   # cap = equity×risk_pct×sym_mult(=1.0)
    _kw = dict(equity=equity, risk_pct=risk_pct, combined_mult=1.5, structural_sl=98.0,
               side="long", leg_entries=[100.0, 99.5], leg_weights=[0.6, 0.4])
    # (1) cap 미지정(구 거동) — 총 risk = 1.5×cap(cap 초과 허용 = S1 결함).
    p_uncapped = allocate_leg_risk(**_kw)
    assert p_uncapped.total_risk == pytest.approx(1.5 * cap)
    # (2) cap 지정(수정 후) — Σ(qty_i×|entry_i−sl|) = 총 risk ≤ per-trade cap.
    p_capped = allocate_leg_risk(**_kw, risk_budget_cap=cap)
    assert p_capped.total_risk == pytest.approx(cap)
    assert p_capped.total_risk <= cap + 1e-6
    # 레그 분배(0.6/0.4)·불변식 Σleg==budget 은 보존.
    assert p_capped.legs[0].risk == pytest.approx(0.6 * cap)
    assert p_capped.legs[1].risk == pytest.approx(0.4 * cap)


def test_risk_budget_cap_noop_below_cap():
    # cap 이하 배수(0.8)는 budget<cap 이라 min no-op(byte-identical) — 축소 방향 배수 보존.
    p = allocate_leg_risk(equity=10000.0, risk_pct=0.01, combined_mult=0.8, structural_sl=98.0,
                          side="long", leg_entries=[100.0, 99.5], leg_weights=[0.6, 0.4],
                          risk_budget_cap=100.0)
    assert p.total_risk == pytest.approx(80.0)
