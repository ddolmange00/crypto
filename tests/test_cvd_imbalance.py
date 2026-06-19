"""tests/test_cvd_imbalance.py — A2 spot-perp CVD 불균형 순수함수 검증."""
from __future__ import annotations

import math

from engine.observe.analysis.cvd_imbalance import net_taker_imbalance, spot_perp_divergence


def test_imbalance_all_buy_is_plus_one():
    # taker_buy == total → 전량 능동매수 → +1.
    assert net_taker_imbalance([(100.0, 100.0), (50.0, 50.0)]) == 1.0


def test_imbalance_all_sell_is_minus_one():
    # taker_buy == 0 → 전량 능동매도 → −1.
    assert net_taker_imbalance([(100.0, 0.0), (50.0, 0.0)]) == -1.0


def test_imbalance_balanced_is_zero():
    # taker_buy == total/2 → 균형 → 0.
    assert net_taker_imbalance([(100.0, 50.0), (200.0, 100.0)]) == 0.0


def test_imbalance_volume_weighted():
    # 큰 봉이 더 큰 가중 — Σ(2tb−v)/Σv.
    # (100,75)→delta+50 ; (10,0)→delta−10. Σdelta=40, Σv=110 → 0.3636...
    v = net_taker_imbalance([(100.0, 75.0), (10.0, 0.0)])
    assert math.isclose(v, 40.0 / 110.0, rel_tol=1e-9)


def test_imbalance_lookback_window():
    bars = [(100.0, 0.0)] * 5 + [(100.0, 100.0)] * 3  # 최근 3봉만 보면 전량매수
    assert net_taker_imbalance(bars, lookback=3) == 1.0


def test_imbalance_none_guards():
    assert net_taker_imbalance([]) is None
    assert net_taker_imbalance([(0.0, 0.0)]) is None        # Σvol 0
    assert net_taker_imbalance([(float("nan"), 1.0)]) is None
    assert net_taker_imbalance([(-5.0, 1.0)]) is None        # 음수 vol 제외 → Σvol 0


def test_imbalance_clamps_corrupt_taker_buy():
    # taker_buy > total (손상) → total 로 clamp → +1 (>1 폭주 방지).
    assert net_taker_imbalance([(100.0, 150.0)]) == 1.0
    # taker_buy 음수 → 0 clamp → −1.
    assert net_taker_imbalance([(100.0, -20.0)]) == -1.0


def test_divergence_sign():
    # spot 매수우세(+0.5) − perp 매도우세(−0.3) = +0.8 (spot 흡수 → LONG).
    assert math.isclose(spot_perp_divergence(0.5, -0.3), 0.8, rel_tol=1e-9)
    # spot 분산.
    assert math.isclose(spot_perp_divergence(-0.4, 0.2), -0.6, rel_tol=1e-9)


def test_divergence_none_guards():
    assert spot_perp_divergence(None, 0.1) is None
    assert spot_perp_divergence(0.1, None) is None
    assert spot_perp_divergence(float("inf"), 0.1) is None
