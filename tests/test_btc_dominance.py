"""btc_dominance.py 단위 테스트."""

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
    assert phase.btc_long_bonus == 5
    assert phase.eth_long_bonus == 0
    assert phase.altcoin_favored is False


def test_eth_strong_at_57_pct():
    """BTC.D 55~60 → 2단계 ETH 강세 시작."""
    phase = classify_phase(57.0, 12.0)
    assert phase.phase == PHASE_ETH_STRONG
    assert phase.btc_long_bonus == 2
    assert phase.eth_long_bonus == 3
    assert phase.altcoin_favored is False


def test_major_alt_at_52_pct():
    """BTC.D 50~55 → 3단계 메이저 알트."""
    phase = classify_phase(52.0, 15.0)
    assert phase.phase == PHASE_MAJOR_ALT
    assert phase.btc_long_bonus == 0
    assert phase.eth_long_bonus == 3
    assert phase.altcoin_favored is True


def test_alt_season_at_45_pct():
    """BTC.D <50 → 4단계 알트시즌. BTC 감점."""
    phase = classify_phase(45.0, 18.0)
    assert phase.phase == PHASE_ALT_SEASON
    assert phase.btc_long_bonus == -3
    assert phase.eth_long_bonus == 2
    assert phase.altcoin_favored is True


def test_long_bonus_for_symbol():
    phase = classify_phase(57.0, 12.0)  # ETH_STRONG
    assert phase.long_bonus_for("BTCUSDT") == 2
    assert phase.long_bonus_for("ETHUSDT") == 3
    assert phase.long_bonus_for("SOLUSDT") == 0   # altcoin_favored False


def test_long_bonus_for_altcoin_in_major_alt_phase():
    phase = classify_phase(52.0, 15.0)  # MAJOR_ALT
    assert phase.long_bonus_for("SOLUSDT") == 3   # altcoin_favored True
    assert phase.long_bonus_for("XRPUSDT") == 3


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
