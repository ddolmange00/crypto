"""tests/test_win_prior.py — EV Stage-2 셋업별 승률 prior + shrinkage (2026-07-05)."""
from __future__ import annotations

from engine.decide.grade.win_prior import (
    prior_trend, prior_revert, is_trend_following,
    setup_win_prior, shrink_k, shrunk_p_win,
)


def test_priors_default():
    assert prior_trend() == 0.40
    assert prior_revert() == 0.55


def test_is_trend_following_ssot():
    # regime_side_gate._TREND_FOLLOWING SSOT 재사용
    assert is_trend_following("TrendPullback")
    assert is_trend_following("Breakdown")
    assert is_trend_following("Day15m")
    assert not is_trend_following("ZoneScenario")     # 평균회귀성
    assert not is_trend_following("FearGreedExtreme")
    assert not is_trend_following("")                 # unknown → revert(보수)


def test_setup_win_prior():
    assert setup_win_prior("TrendPullback") == 0.40
    assert setup_win_prior("ZoneScenario") == 0.55


def test_shrunk_missing_data_returns_prior():
    assert shrunk_p_win("ZoneScenario", "swing", None, 0) == 0.55
    assert shrunk_p_win("ZoneScenario", "swing", 0.3, 0) == 0.55
    assert shrunk_p_win("ZoneScenario", "swing", 0.3, None) == 0.55
    assert shrunk_p_win("TrendPullback", "swing", None, 100) == 0.40


def test_shrunk_formula(monkeypatch):
    # k 고정(기본값 변경에 안정적)
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "40")
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K_SCALP", "20")
    # raw 0.3, prior 0.55(revert), n=40, k=40(swing) → 0.55+(0.3-0.55)*40/80 = 0.425
    assert abs(shrunk_p_win("ZoneScenario", "swing", 0.3, 40) - 0.425) < 1e-9
    # n→∞ → raw
    assert abs(shrunk_p_win("ZoneScenario", "swing", 0.3, 1_000_000) - 0.3) < 1e-3
    # trend prior: raw 0.2, prior 0.40, n=10, k=20(scalp) → 0.40+(0.2-0.40)*10/30 = 0.333
    assert abs(shrunk_p_win("Scalp1m", "scalp", 0.2, 10) - (0.40 - 0.2/3)) < 1e-9


def test_shrunk_clamped():
    assert 0.0 < shrunk_p_win("X", "swing", 0.0, 100) < 1.0
    assert 0.0 < shrunk_p_win("X", "swing", 1.0, 100) < 1.0
    # 범위 밖 raw → prior (방어)
    assert shrunk_p_win("ZoneScenario", "swing", 1.5, 100) == 0.55
    assert shrunk_p_win("ZoneScenario", "swing", -0.1, 100) == 0.55


def test_shrink_k_by_style():
    # 대표님 2026-07-05 이론 주도 판정 → 기본 swing 150/scalp 70(실측 저신뢰 상향)
    assert shrink_k("scalp") == 70.0
    assert shrink_k("SCALP_3m") == 70.0
    assert shrink_k("swing") == 150.0
    assert shrink_k("") == 150.0


def test_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.35")
    monkeypatch.setenv("CRYPTO_EV_PRIOR_REVERT", "0.50")
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "30")
    assert prior_trend() == 0.35
    assert prior_revert() == 0.50
    assert shrink_k("swing") == 30.0
