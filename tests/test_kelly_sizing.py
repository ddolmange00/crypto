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


def test_kelly_negative_edge_scout_floor(monkeypatch):
    """⭐P1(§a, 2026-06-29): win 30% → edge 음수. 구 risk_pct=0(no-entry) 폐기 →
    eighth-Kelly scout 바닥(base×0.125). Kelly≠-EV 하드플로어(死의 나선 차단). fallback_pct
    기본 0.02·cap 0.05 → scout = 0.02×0.125 = 0.0025."""
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_KELLY_SCOUT_FRACTION", raising=False)
    r = compute_kelly_size(
        "test", equity=10_000.0,
        win_rate=0.3, avg_win_r=1.0, avg_loss_r=1.0,
        sample_size=50,
    )
    assert r.full_kelly is not None and r.full_kelly < 0
    assert r.risk_pct == pytest.approx(0.0025)   # 0.02(base) × 0.125(eighth)
    assert "scout floor" in r.reason
    assert not r.used_fallback


def test_kelly_tiny_positive_edge_floored_to_scout(monkeypatch):
    """⭐P1(§a): positive 이지만 sub-scout 인 edge 도 scout 바닥으로 floor(항상 scout 바닥).
    win 50.2%, payoff 1 → f*=0.004, half=0.002 < scout(0.02×0.125=0.0025) → 0.0025."""
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "0.5")
    monkeypatch.setenv("CRYPTO_KELLY_MAX_PCT", "0.05")
    monkeypatch.delenv("CRYPTO_KELLY_SCOUT_FRACTION", raising=False)
    r = compute_kelly_size(
        "test", equity=10_000.0,
        win_rate=0.502, avg_win_r=1.0, avg_loss_r=1.0, sample_size=50,
    )
    assert r.full_kelly is not None and r.full_kelly > 0   # positive edge
    assert r.risk_pct == pytest.approx(0.0025)             # but floored to scout
    assert "floor@" in r.reason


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


def test_kelly_history_no_wins_sufficient_sample_scout_floor(monkeypatch):
    """⭐P1(§a, 대표님 2026-06-29 "항상 scout 바닥"): 표본 충분 + 승리 0건(검증손실)이라도
    no-entry(0%) 아닌 eighth-Kelly scout 바닥. IMP-347 의 'proven loss→no entry'를 §a 가 대체
    (Kelly≠-EV 하드플로어, 차단=RR<1/risk; testnet scout 로 死의나선 차단). scout=0.02×0.125=0.0025."""
    monkeypatch.setenv("CRYPTO_KELLY_MIN_SAMPLE", "5")
    monkeypatch.delenv("CRYPTO_KELLY_SCOUT_FRACTION", raising=False)
    r = compute_kelly_size(
        "test", equity=10_000.0,
        pnl_r_history=[-1.0] * 10,
        fallback_pct=0.02,
    )
    assert not r.used_fallback
    assert r.risk_pct == pytest.approx(0.0025)
    assert "scout floor" in r.reason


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


# ── S4 (전략층 §5.6-6): 전략별 kelly fraction override ───────────────────────────
def test_fraction_override_scales_risk():
    from engine.risk.risk.kelly_sizing import compute_kelly_size
    # 약한 엣지(f*=0.04)로 cap(0.05) 미포화 구간에서 fraction 효과를 직접 관측.
    kw = dict(win_rate=0.52, avg_win_r=1.0, avg_loss_r=1.0, sample_size=100)
    base = compute_kelly_size("t", 10_000, fallback_pct=0.02, **kw)
    quarter = compute_kelly_size("t", 10_000, fallback_pct=0.02,
                                 fraction_override=0.25, **kw)
    assert quarter.fraction_applied == 0.25
    assert base.fraction_applied != 0.25            # 전역 기본(env half-Kelly)과 구분
    assert quarter.risk_pct < base.risk_pct         # fraction 축소 → risk 축소(cap 미포화 가정)


def test_fraction_override_invalid_ignored():
    """(0,1] 밖·비유한 override 는 무시(전역 유지 — byte-identical)."""
    from engine.risk.risk.kelly_sizing import compute_kelly_size
    kw = dict(win_rate=0.6, avg_win_r=1.5, avg_loss_r=1.0, sample_size=100)
    base = compute_kelly_size("t", 10_000, fallback_pct=0.02, **kw)
    for bad in (1.5, 0.0, -0.25, float("nan"), "x"):
        r = compute_kelly_size("t", 10_000, fallback_pct=0.02, fraction_override=bad, **kw)
        assert r.risk_pct == base.risk_pct and r.fraction_applied == base.fraction_applied


def test_explicit_env_beats_strategy_fraction_override(monkeypatch):
    """deep-review S2: 불변규약 1 — explicit CRYPTO_KELLY_FRACTION 이 전략 override 를 이긴다."""
    from engine.risk.risk.kelly_sizing import compute_kelly_size
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "0.25")
    kw = dict(win_rate=0.52, avg_win_r=1.0, avg_loss_r=1.0, sample_size=100)
    r = compute_kelly_size("t", 10_000, fallback_pct=0.02, fraction_override=1.0, **kw)
    assert r.fraction_applied == 0.25          # env 우선(override 1.0 무시)


def test_strategy_fraction_applies_when_env_unset(monkeypatch):
    """env 미설정 시에는 전략 override 가 전역 default(0.5)를 대체."""
    from engine.risk.risk.kelly_sizing import compute_kelly_size
    monkeypatch.delenv("CRYPTO_KELLY_FRACTION", raising=False)
    kw = dict(win_rate=0.52, avg_win_r=1.0, avg_loss_r=1.0, sample_size=100)
    r = compute_kelly_size("t", 10_000, fallback_pct=0.02, fraction_override=0.25, **kw)
    assert r.fraction_applied == 0.25
