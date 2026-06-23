"""btc_dominance.py 단위 테스트.

R9/dormant-정리(2026-06-23): 방향 가산점(btc/eth_long_bonus·altcoin_favored·long/short_bonus_for)
제거 — 소비처 0(dead) + 방향=setup주도 도리 위반. phase 분류만 테스트(daily_bias_report 소비).
"""

from __future__ import annotations

from engine.observe.analysis.btc_dominance import (
    PHASE_ALT_SEASON,
    PHASE_BTC_STRONG,
    PHASE_ETH_STRONG,
    PHASE_MAJOR_ALT,
    classify_phase,
)


def test_btc_strong_at_60_pct():
    """BTC.D ≥60 → 1단계 BTC 강세."""
    phase = classify_phase(62.5, 9.0)
    assert phase.phase == PHASE_BTC_STRONG
    assert phase.btc_dominance_pct == 62.5


def test_eth_strong_at_57_pct():
    """BTC.D 55~60 → 2단계 ETH 강세 시작."""
    phase = classify_phase(57.0, 12.0)
    assert phase.phase == PHASE_ETH_STRONG


def test_major_alt_at_52_pct():
    """BTC.D 50~55 → 3단계 메이저 알트."""
    phase = classify_phase(52.0, 15.0)
    assert phase.phase == PHASE_MAJOR_ALT


def test_alt_season_at_45_pct():
    """BTC.D <50 → 4단계 알트시즌."""
    phase = classify_phase(45.0, 18.0)
    assert phase.phase == PHASE_ALT_SEASON


def test_boundary_60_pct_is_btc_strong():
    """경계값 60.0 → BTC_STRONG (>= 비교)."""
    phase = classify_phase(60.0, 10.0)
    assert phase.phase == PHASE_BTC_STRONG


def test_boundary_50_pct_is_major_alt():
    """경계값 50.0 → MAJOR_ALT (>= 비교)."""
    phase = classify_phase(50.0, 17.0)
    assert phase.phase == PHASE_MAJOR_ALT


def test_just_below_50_is_alt_season():
    phase = classify_phase(49.9, 18.0)
    assert phase.phase == PHASE_ALT_SEASON
