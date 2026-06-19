"""IMP-284 ③-C Slice6 — 구조 기반 동적 leg1:leg2 비중 검증.

핵심 불변식:
- 강한 구조(골든포켓 0.618)+SL 여유+저변동 → leg2 비중↑(cap). 약함/SL근접/고변동 → leg2↓.
- 비중 합=1.0. 입력불량 → None. floor/cap clamp. structure 강할수록 leg2↑(monotonic).
"""
from __future__ import annotations

from engine.execute.execution.ladder_weights import compute_dynamic_leg_weights


def _w(strategy="fib_golden_pocket", level="fib_0.618", entry=100.0, sl=95.0,
       leg2=97.0, atr=None):
    return compute_dynamic_leg_weights(
        entry=entry, structural_sl=sl, leg2_price=leg2,
        strategy=strategy, level=level, atr_1h=atr)


def test_weights_sum_to_one():
    w = _w()
    assert abs(w.leg1 + w.leg2 - 1.0) < 1e-9


def test_golden_pocket_strong_geometry_hits_cap():
    # structure 1.0 + depth 1.0(entry_gap 0.6R) + sl_safety 높음 → leg2 cap(0.70).
    w = _w(level="fib_0.618", entry=100.0, sl=95.0, leg2=97.0)
    assert w.leg2 == 0.70 and abs(w.leg1 - 0.30) < 1e-9


def test_invalid_risk_r_returns_none():
    assert compute_dynamic_leg_weights(
        entry=100.0, structural_sl=100.0, leg2_price=99.0,
        strategy="nearest_swing", level="swing_low") is None


def test_structure_monotonic_golden_gt_swing_gt_fixed():
    # 동일 geometry 에서 구조 신뢰도 강할수록 leg2 비중 크다.
    g = _w(strategy="fib_golden_pocket", level="fib_0.618").leg2
    s = _w(strategy="nearest_swing", level="swing_low").leg2
    f = _w(strategy="fixed_fraction", level="fraction_0.33").leg2
    assert g >= s >= f


def test_vol_penalty_reduces_leg2():
    base = _w(strategy="nearest_swing", level="swing_low", atr=None).leg2
    # 고변동(atr/risk_R 큰) → vol_penalty↑ → leg2↓.
    hi_vol = _w(strategy="nearest_swing", level="swing_low", atr=10.0).leg2  # atr/5=2.0 → penalty 1
    assert hi_vol < base


def test_sl_proximity_reduces_leg2():
    # leg2 가 SL 에 가까우면(sl_gap_R 작음) sl_safety↓ → leg2↓.
    far = _w(strategy="nearest_swing", level="swing_low", entry=100, sl=95, leg2=97.0).leg2
    near = _w(strategy="nearest_swing", level="swing_low", entry=100, sl=95, leg2=95.4).leg2
    assert near < far


def test_floor_cap_clamp(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_WEIGHT_FLOOR", "0.50")
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_WEIGHT_CAP", "0.55")
    w = _w(level="fib_0.618", entry=100.0, sl=95.0, leg2=97.0)  # 자연값 0.85 → cap 0.55.
    assert w.leg2 == 0.55
    # 약한 구조+고변동 → 자연값 0.4875 < floor 0.50 → floor.
    w2 = _w(strategy="fixed_fraction", level="fraction_0.33", entry=100, sl=95, leg2=95.4, atr=10.0)
    assert w2.leg2 == 0.50
