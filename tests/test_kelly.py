"""kelly.py 단위 테스트."""

from __future__ import annotations

from engine.risk.kelly import (
    compute_kelly,
    kelly_from_trades,
    recommended_risk_pct,
)


def test_balanced_50_50_zero_kelly():
    """WR 50% + 1:1 payoff → Kelly 0."""
    k = compute_kelly(win_rate=0.5, avg_win_r=1.0, avg_loss_r=1.0)
    assert k is not None
    assert k.full_kelly == 0.0


def test_positive_edge_kelly_positive():
    """WR 60% + 1:1 → Kelly +0.2."""
    k = compute_kelly(win_rate=0.6, avg_win_r=1.0, avg_loss_r=1.0)
    assert abs(k.full_kelly - 0.2) < 1e-9
    assert abs(k.half_kelly - 0.1) < 1e-9


def test_negative_edge_kelly_negative():
    """WR 40% + 1:1 → 음수 (진입 X)."""
    k = compute_kelly(win_rate=0.4, avg_win_r=1.0, avg_loss_r=1.0)
    assert k.full_kelly < 0


def test_better_payoff_higher_kelly():
    """동일 WR에서 payoff 좋을수록 Kelly 큼."""
    k1 = compute_kelly(win_rate=0.5, avg_win_r=1.0, avg_loss_r=1.0)
    k2 = compute_kelly(win_rate=0.5, avg_win_r=2.0, avg_loss_r=1.0)
    assert k2.full_kelly > k1.full_kelly


def test_invalid_win_rate_returns_none():
    assert compute_kelly(win_rate=1.5, avg_win_r=1.0, avg_loss_r=1.0) is None
    assert compute_kelly(win_rate=-0.1, avg_win_r=1.0, avg_loss_r=1.0) is None


def test_zero_avg_loss_returns_none():
    assert compute_kelly(win_rate=0.6, avg_win_r=1.0, avg_loss_r=0.0) is None


def test_kelly_from_trades():
    # 60% 승률 + 1:1 payoff
    pnl = [+1.0] * 6 + [-1.0] * 4
    k = kelly_from_trades(pnl, min_sample=10)
    assert k is not None
    assert k.win_rate == 0.6
    assert abs(k.full_kelly - 0.2) < 1e-9


def test_kelly_from_trades_insufficient_sample():
    pnl = [+1.0, -1.0]
    assert kelly_from_trades(pnl, min_sample=30) is None


def test_recommended_risk_pct_positive():
    """양수 Kelly → recommended > 0, cap 적용."""
    k = compute_kelly(win_rate=0.7, avg_win_r=2.0, avg_loss_r=1.0)
    r = recommended_risk_pct(k, cap_pct=0.02)
    assert 0 < r <= 0.02


def test_recommended_risk_pct_negative_kelly_zero():
    """음수 Kelly → 0 (진입 X)."""
    k = compute_kelly(win_rate=0.3, avg_win_r=1.0, avg_loss_r=1.0)
    r = recommended_risk_pct(k)
    assert r == 0.0
