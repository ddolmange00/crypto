"""tests/test_kelly_sizing.py — Half Kelly 동적 포지션 사이징.

⭐ 2026-05-23 Phase B 포팅 검증.

커버:
- compute_kelly_size: pnl_r_history / 메트릭 직접 주입 / fallback
- Half Kelly fraction (×0.5) 적용
- max_pct hard cap
- 음수 edge → 0.0 + reason
- min_sample 미만 → fallback
- env toggle (CRYPTO_KELLY_ENABLED=0)
- NaN/Inf/<=0 입력 견고성
"""

from __future__ import annotations

import pytest

from engine.risk.risk.kelly_sizing import (
    compute_kelly_size,
    is_kelly_enabled,
    kelly_fraction,
    kelly_max_pct,
)


# ─────────────────────────────────────────────────────────────────────────────
# 직접 메트릭 주입
# ─────────────────────────────────────────────────────────────────────────────
def test_kelly_positive_edge_half_applied(monkeypatch):
    """win 60%, avg_win=1R, avg_loss=1R → f*=0.2, Half=0.1, capped to 0.05."""
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "0.5")
    monkeypatch.setenv("CRYPTO_KELLY_MAX_PCT", "0.05")
    r = compute_kelly_size(
        "test_signal", equity=10_000.0,
        win_rate=0.6, avg_win_r=1.0, avg_loss_r=1.0,
        sample_size=50,
    )
    # f* = (1*0.6 - 0.4)/1 = 0.2; Half = 0.10; cap 0.05
    assert r.full_kelly == pytest.approx(0.2)
    assert r.risk_pct == pytest.approx(0.05)
    assert not r.used_fallback


def test_kelly_negative_edge_blocks_entry(monkeypatch):
    """win 30%, avg_win=1, avg_loss=1 → edge 음수 → risk_pct=0."""
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "1")
    r = compute_kelly_size(
        "test", equity=10_000.0,
        win_rate=0.3, avg_win_r=1.0, avg_loss_r=1.0,
        sample_size=50,
    )
    assert r.full_kelly is not None and r.full_kelly < 0
    assert r.risk_pct == 0.0
    assert "non-positive edge" in r.reason


def test_kelly_half_below_cap(monkeypatch):
    """f*=0.04, half=0.02 → cap 0.05 미만 그대로."""
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "0.5")
    monkeypatch.setenv("CRYPTO_KELLY_MAX_PCT", "0.05")
    # win 52%, payoff 1 → f* = (1*0.52-0.48)/1 = 0.04
    r = compute_kelly_size(
        "test", equity=10_000.0,
        win_rate=0.52, avg_win_r=1.0, avg_loss_r=1.0,
        sample_size=50,
    )
    assert r.risk_pct == pytest.approx(0.02)


# ─────────────────────────────────────────────────────────────────────────────
# pnl_r_history 경로
# ─────────────────────────────────────────────────────────────────────────────
def test_kelly_from_history_min_sample_insufficient(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELLY_MIN_SAMPLE", "20")
    r = compute_kelly_size(
        "test", equity=10_000.0,
        pnl_r_history=[1.0, -1.0, 1.0, -1.0, 1.0],  # 5 < 20
        fallback_pct=0.015,
    )
    assert r.used_fallback
    assert r.risk_pct == pytest.approx(0.015)
    assert "sample" in r.reason


def test_kelly_from_history_sufficient_positive_edge(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELLY_MIN_SAMPLE", "10")
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "0.5")
    monkeypatch.setenv("CRYPTO_KELLY_MAX_PCT", "0.1")
    # 14 wins of 2R, 6 losses of 1R → win_rate=0.7, b=2 → f*=(2*0.7-0.3)/2=0.55
    hist = [2.0] * 14 + [-1.0] * 6
    r = compute_kelly_size(
        "test", equity=10_000.0, pnl_r_history=hist,
    )
    assert r.full_kelly == pytest.approx(0.55, abs=0.001)
    # Half = 0.275; cap 0.10
    assert r.risk_pct == pytest.approx(0.1)
    assert not r.used_fallback


def test_kelly_history_no_wins_sufficient_sample_no_entry(monkeypatch):
    """IMP-347 (Codex S1): 표본 충분(n>=min_sample) + 승리 0건 = 검증된 음수 엣지
    → fallback(base) 이 아니라 no entry(0%). fallback 은 '데이터 부족'용일 뿐."""
    monkeypatch.setenv("CRYPTO_KELLY_MIN_SAMPLE", "5")
    r = compute_kelly_size(
        "test", equity=10_000.0,
        pnl_r_history=[-1.0] * 10,
        fallback_pct=0.02,
    )
    assert not r.used_fallback
    assert r.risk_pct == pytest.approx(0.0)
    assert "no entry" in r.reason


def test_kelly_history_no_losses_falls_back(monkeypatch):
    """승리만 있고 손실 0건 → payoff 미정의 → 보수적 fallback 유지(검증된 손실 아님)."""
    monkeypatch.setenv("CRYPTO_KELLY_MIN_SAMPLE", "5")
    r = compute_kelly_size(
        "test", equity=10_000.0,
        pnl_r_history=[2.0] * 10,
        fallback_pct=0.02,
    )
    assert r.used_fallback
    assert r.risk_pct == pytest.approx(0.02)


# ─────────────────────────────────────────────────────────────────────────────
# env toggle / edge cases
# ─────────────────────────────────────────────────────────────────────────────
def test_kelly_disabled_returns_fallback(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "0")
    r = compute_kelly_size(
        "test", equity=10_000.0,
        win_rate=0.7, avg_win_r=2.0, avg_loss_r=1.0,
        fallback_pct=0.015,
    )
    assert r.used_fallback
    assert r.risk_pct == pytest.approx(0.015)


def test_kelly_invalid_equity_zero():
    r = compute_kelly_size("test", equity=0.0, win_rate=0.6, avg_win_r=1.0, avg_loss_r=1.0)
    assert r.risk_pct == 0.0
    assert "equity" in r.reason


def test_kelly_invalid_equity_nan():
    r = compute_kelly_size("test", equity=float("nan"), win_rate=0.6, avg_win_r=1.0, avg_loss_r=1.0)
    assert r.risk_pct == 0.0


def test_kelly_no_history_no_metrics_falls_back():
    r = compute_kelly_size("test", equity=10_000.0, fallback_pct=0.01)
    assert r.used_fallback
    assert r.risk_pct == pytest.approx(0.01)


def test_kelly_fallback_capped_to_max(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELLY_MAX_PCT", "0.03")
    r = compute_kelly_size("test", equity=10_000.0, fallback_pct=0.10)
    # fallback 도 cap 적용
    assert r.risk_pct == pytest.approx(0.03)


def test_kelly_fraction_clamped(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "1.5")  # > 1.0 → clamp 1.0
    assert kelly_fraction() == 1.0
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "-0.5")
    assert kelly_fraction() == 0.0
