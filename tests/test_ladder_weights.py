"""IMP-284 ③-C Slice6 — 구조 기반 동적 leg1:leg2 비중 검증.

핵심 불변식:
- 강한 구조(골든포켓 0.618)+SL 여유+저변동 → leg2 비중↑(cap). 약함/SL근접/고변동 → leg2↓.
- 비중 합=1.0. 입력불량 → None. floor/cap clamp. structure 강할수록 leg2↑(monotonic).
"""
from __future__ import annotations

import pytest

from engine.execute.execution.ladder_weights import compute_dynamic_leg_weights


def _w(strategy="fib_golden_pocket", level="fib_0.618", entry=100.0, sl=95.0,
       leg2=97.0, atr=None):
    return compute_dynamic_leg_weights(
        entry=entry, structural_sl=sl, leg2_price=leg2,
        strategy=strategy, level=level, atr_1h=atr)


def test_weights_sum_to_one():
    w = _w()
    assert abs(w.leg1 + w.leg2 - 1.0) < 1e-9


def test_golden_pocket_strong_geometry_high_but_decreasing():
    # §b/B2: 강한 구조 → leg2 상단 근처(>0.45)이나 decreasing 불변식상 leg2 ≤ leg1(증가형 금지).
    # 구 cap=0.70(leg2>leg1) → 재매핑 cap 0.50.
    w = _w(level="fib_0.618", entry=100.0, sl=95.0, leg2=97.0)
    assert w.leg2 <= 0.50 and w.leg1 >= w.leg2
    assert w.leg2 > 0.45   # 강한 구조라 floor(0.25)보다 상단 근처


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


def test_decreasing_hardcap_overrides_env(monkeypatch):
    # §b/B2: env cap 0.55 줘도 decreasing 하드캡 0.50(증가형 금지=매매방식, env 로 못 깸).
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_WEIGHT_CAP", "0.55")
    w = _w(level="fib_0.618", entry=100.0, sl=95.0, leg2=97.0)
    assert w.leg2 <= 0.50 and w.leg1 >= w.leg2
    # floor==cap(둘 다 0.50) → 재매핑 상수 0.50.
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_WEIGHT_FLOOR", "0.50")
    w2 = _w(strategy="fixed_fraction", level="fraction_0.33").leg2
    assert w2 == pytest.approx(0.50)


def test_no_increasing_weights_under_any_env(monkeypatch):
    # ⭐ decreasing 불변식: 어떤 env(cap 0.99·floor 0.90)도 leg2 ≤ 0.50 ≤ leg1 (증가형 절대 불가).
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_WEIGHT_CAP", "0.99")
    monkeypatch.setenv("CRYPTO_LADDER_LEG2_WEIGHT_FLOOR", "0.90")
    w = _w(level="fib_0.618", entry=100.0, sl=95.0, leg2=97.0)
    assert w.leg2 <= 0.50 and w.leg1 >= 0.50
